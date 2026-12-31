"""
top100_render.py

Rendering for the Top 100 page - app.py's page_top100() is a thin
wrapper that calls render_top100_page() here, same split compounder_ui.
py already established for the Trading Cost tab (a *_render.py/*_ui.py
module owns markup, app.py owns the page function/owner gate/nav
wiring). Reads top100_store.py directly (no Streamlit dependency in
that module) and top100_engine.py for the pure composite/changes math.
"""

import base64
import datetime as _dt
import hashlib
import html
import json
import os

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import ai_auth_state
import compounder_ui
import data_export_engine
import drop_chip_store
import fcf_valuation_engine
import i18n
import peer_context
import quote_snapshot_store
import resolver_engine
import rising_stars_engine
import rising_stars_store
import scan_store
import snapshot_store
import support_levels_store
import cyclical_gems_render
import card_extras_render
import estimate_revision_render
import temp_setback_render
import top100_engine
import top100_store
import trading_cost_engine


def _truthy(v):
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


# Commit 3 rollout flag - same {"1","true","yes","on"} truthy convention
# and same "module-level flag on the feature's own *_render.py/*_ui.py
# module" placement as compounder_ui.TRADING_COST_ENABLED, but the
# SEMANTICS are inverted from that precedent: TRADING_COST_ENABLED
# unset/false means the tab doesn't exist at all for anyone, whereas
# TOP100_PUBLIC unset/false means the page exists but is owner-only
# (page_top100() in app.py checks ai_gate.is_owner() when this is
# False - same independent, page-function-level check page_admin_
# dashboard() itself uses) so the owner can review several nights of
# real scores before flipping this to true and opening the page to
# everyone. Default false is deliberate per the task's own instruction.
TOP100_PUBLIC = _truthy(os.environ.get("TOP100_PUBLIC"))

# Tradability chip threshold (task's own words: "any name whose latest
# recorded spread exceeds 1%") - a DIFFERENT number from trading_cost_
# engine's own TIGHT/WIDE thresholds (0.5/1.5) and now_spread_
# classification's own (0.5/2.0) - deliberately a third, independent
# scale for a third, independent purpose (this is a "is this name even
# worth trying to trade" flag on a stock-QUALITY page, not a spread-
# classification widget), so intentionally not reusing either constant.
TRADABILITY_SPREAD_THRESHOLD_PCT = 1.0

_SCORE_BAND_COLOR = {1: "red", 2: "red", 3: "amber", 4: "green", 5: "green"}

# v2 amendment: sentiment 3-way collapse of the site's own real per-
# ticker "Psychology" number (nightly_scan.py's fear-greed-fomo score,
# now carried onto the pool row - see top100_engine.select_top100_
# pool()'s own comment). Boundaries are the SAME ones deep_dive_engine.
# analyze()'s own 5-state classification already uses (>20 FEARFUL,
# 5..20 CALM, -5..5 NEUTRAL, -20..-5 GREEDY, <-20 OVERHEATED) merged
# down to the task's own requested 3 states: CALM and NEUTRAL both
# read as "neutral" here, GREEDY and OVERHEATED both read as "greedy" -
# deep_dive_engine.py itself is not imported (a heavy module with its
# own side effects at import time in some paths - not worth the
# coupling for three comparisons against a number already on the row).
_SENTIMENT_FEARFUL_MIN = 20
_SENTIMENT_GREEDY_MAX = -5


def _sentiment_bucket(psychology):
    """None if there's no Psychology reading at all (never guessed);
    otherwise "fearful"/"neutral"/"greedy"."""
    if psychology is None:
        return None
    if psychology > _SENTIMENT_FEARFUL_MIN:
        return "fearful"
    if psychology < _SENTIMENT_GREEDY_MAX:
        return "greedy"
    return "neutral"


_SENTIMENT_COLOR = {"fearful": "blue", "neutral": None, "greedy": "amber"}
_SEVERITY_ALERT_MIN = 4


def _t(key, lang, **fmt):
    return i18n.t(f"top100.{key}", lang, **fmt)


# -----------------------------------------------------------------
# Top 100 Ranking Rework (25 Sep 2026, owner-approved mock, "top100_
# research_ranking_mock_2.html"): the four-way sort bar above the
# tabs. All display-layer - reads the same "composite"/"score_row"
# _enriched_pool() already computes, never re-derives a score.
# -----------------------------------------------------------------

SORT_RESEARCH = "research"
SORT_VALUE_TODAY = "value_today"
SORT_VALUE_SCORE = "value_score"
SORT_SEVERITY = "severity"

# Order matches the task's own a/b/c/d listing - also the sort bar's
# own left-to-right option order and the methodology panel's own
# per-view explanation order.
SORT_MODES = [SORT_RESEARCH, SORT_VALUE_TODAY, SORT_VALUE_SCORE, SORT_SEVERITY]

# "Best value today" gate (task's own words: "Research Score >= 70") -
# rows below this are not reordered, they are not shown in that view
# at all.
VALUE_TODAY_GATE = 70

# Sentinel sort keys for a missing numeric field, so a tie-break or a
# primary sort key never crashes on None - always sorts LAST among its
# peers (a missing MOS/severity is never treated as "best").
_MISSING_MOS_KEY = -1_000_000
_MISSING_SEVERITY_KEY = -1


def _key_research(row):
    """Point 2a: Research Score desc, ties by higher MOS, then ticker
    A-Z. Only ever called on rated rows (composite is not None)."""
    mos = row.get("mos_pct")
    return (-row["composite"], -(mos if mos is not None else _MISSING_MOS_KEY), row["ticker"])


def _key_value_today(row):
    """Point 2b: live MOS desc (the gate itself is applied by the
    caller before sorting) - ticker A-Z breaks a tie."""
    mos = row.get("mos_pct")
    return (-(mos if mos is not None else _MISSING_MOS_KEY), row["ticker"])


def _key_value_score(row):
    """Point 2c: the site's own numeric ordering, unchanged semantics -
    Value Score desc, ticker A-Z breaks a tie (the tie-break itself is
    new, purely for a deterministic render; the ordering it breaks
    ties within is untouched)."""
    return (-row["value_score"], row["ticker"])


def _key_severity(row):
    """Point 2d: inversion severity desc (5 first), sub-sorted by
    Research Score desc within each severity band. A rated row that
    somehow has no inversion severity (the model can, in principle,
    return one even when not NOT RATED) sorts after severity 1, never
    treated as the worst-case top of the list."""
    score_row = row.get("score_row") or {}
    severity = score_row.get("inversion_severity")
    return (-(severity if severity is not None else _MISSING_SEVERITY_KEY), -row["composite"], row["ticker"])


def _sort_and_gate_rated(rows, sort_mode):
    """Every RATED row (composite is not None), gated and sorted per
    the active sort mode. Point 3's bottom-shelf rows (composite is
    None) are never returned here - callers add the shelf separately
    (Full 100 tab only; the Top 20 tabs never show it at all, per the
    task's own "excluded from Top-20 tabs entirely" instruction).

    Interleave choice for point 3's "under the Value Score view they
    may instead interleave normally... implementer's choice" clause:
    this codebase keeps unrated companies shelved under EVERY sort
    view, Value Score included - one consistent code path rather than
    a special case, reported as such in this task's own commit
    message."""
    rated = [r for r in rows if r["composite"] is not None]
    if sort_mode == SORT_VALUE_TODAY:
        rated = [r for r in rated if r["composite"] >= VALUE_TODAY_GATE]
        return sorted(rated, key=_key_value_today)
    if sort_mode == SORT_VALUE_SCORE:
        return sorted(rated, key=_key_value_score)
    if sort_mode == SORT_SEVERITY:
        return sorted(rated, key=_key_severity)
    return sorted(rated, key=_key_research)


def _mos_unreliable(row):
    """TASK B (MOS% display rule): same symmetric re-derivation
    _dcf_unreliable_chip_html() above already uses for the plain/high-
    side-only variant - `row` here never carries a stored unreliable
    flag at all (see that function's own docstring), so this is
    re-derived fresh from the row's own intrinsic_value/price, just
    with symmetric=True instead of that chip's symmetric=False."""
    return resolver_engine.dcf_looks_unreliable(
        row.get("intrinsic_value"), row.get("price"), symmetric=True
    )


def _leading_metric(row, sort_mode, lang):
    """(label, value_text) for the row header's leading, sort-defining
    number - the mock's own "the leading number on each row is the one
    doing the sorting" rule."""
    if sort_mode == SORT_VALUE_TODAY:
        mos = row.get("mos_pct")
        mos_display = snapshot_store.display_mos_pct(mos, _mos_unreliable(row), fmt="{:.1f}%", lang=lang)
        return _t("col_mos", lang), (mos_display if mos_display is not None else "—")
    if sort_mode == SORT_VALUE_SCORE:
        return _t("col_value_score", lang), f"{row['value_score']:.1f}"
    if sort_mode == SORT_SEVERITY:
        score_row = row.get("score_row") or {}
        severity = score_row.get("inversion_severity")
        return _t("col_severity", lang), (f"{severity}/5" if severity is not None else "—")
    return _t("col_research_score", lang), f"{row['composite']:.1f}"


def _leading_metric_html(row, sort_mode, lang):
    label, value = _leading_metric(row, sort_mode, lang)
    return (
        "<span style='margin-left:auto;font-size:14px;color:#34d399;font-weight:800;'>"
        f"{html.escape(label)} {html.escape(value)}</span>"
    )


def _dividend_yield_html(dividend_yield_pct, lang):
    """"Div N.N%" (amber #facc15, bold) for a payer (yield > 0), or
    "no div" (muted grey #5b7290, matching the surrounding info text)
    for anything else - non-payer, a genuinely None/missing value (a
    pool row from before this column existed, or a scan row that never
    carried "Dividend Yield %"), or a zero. Never raises and never
    shows a raw "None" - `dividend_yield_pct` is checked for both
    None-ness and sign before any formatting touches it. Shared by the
    row info line (_secondary_metrics_html) and the expanded per-row
    detail panel (_render_row's own st.expander block) so both surfaces
    can never drift."""
    if dividend_yield_pct is not None and dividend_yield_pct > 0:
        return (
            "<span style='color:#facc15;font-weight:700;'>"
            f"{html.escape(_t('div_prefix', lang))} {dividend_yield_pct:.1f}%</span>"
        )
    return f"<span style='color:#5b7290;'>{html.escape(_t('no_div', lang))}</span>"


def _secondary_metrics_html(row, sort_mode, lang):
    """The other stat(s) next to the leading number - whichever of
    Value Score / MOS / Research Score ISN'T already the leading
    metric for this sort mode, same "MOS · Value Score" / "Research ·
    Value Score" pairing the mock shows, plus the dividend yield
    display (26 Sep 2026, owner-approved mock) always appended last -
    display-only, never affects sort order or which metric leads."""
    parts = []
    if sort_mode != SORT_VALUE_SCORE:
        parts.append(f"{html.escape(_t('col_value_score', lang))}: <b style='color:#e6edf5;'>{row['value_score']:.1f}</b>")
    if sort_mode != SORT_VALUE_TODAY and row.get("mos_pct") is not None:
        _mos_text = snapshot_store.display_mos_pct(row["mos_pct"], _mos_unreliable(row), fmt="{:.1f}%", lang=lang)
        parts.append(f"{html.escape(_t('col_mos', lang))}: <b style='color:#e6edf5;'>{html.escape(_mos_text)}</b>")
    if sort_mode != SORT_RESEARCH:
        parts.append(f"{html.escape(_t('col_research_score', lang))}: <b style='color:#e6edf5;'>{row['composite']:.1f}</b>")
    parts.append(_dividend_yield_html(row.get("dividend_yield_pct"), lang))
    return f"<span style='color:#8aa0b8;font-size:12px;'>{' · '.join(parts)}</span>"


def _dimension_tooltip_text(key, dim, lang):
    """The hover title= text for one dimension chip (task's own "full
    name, anchor meaning, justification with source period" - native
    HTML title attribute, same mechanism app.py's own earnings-word
    track chip already uses for a hover tooltip on custom HTML, no JS
    needed). Also the ONE place the tap-expand detail below reuses for
    its own per-dimension heading, so the two surfaces never drift."""
    label = _t(f"dim_{key}", lang)
    anchor = _t(f"dim_anchor_{key}", lang)
    lines = [label, anchor]
    if dim:
        score = dim.get("score")
        just = dim.get("justification")
        period = dim.get("source_period")
        if just:
            score_text = str(score) if score is not None else "—"
            period_text = f" ({period})" if period else ""
            lines.append(f"{_t('col_your_score', lang)}: {score_text}{period_text} — {just}")
    return "\n".join(lines)


def _score_chip_html(key, score, dim, lang):
    """One dimension chip - the score number colour-banded (1-2 red,
    3 amber, 4-5 green - the task's own "colour-banded per the mock"),
    a muted grey "—" chip when the dimension itself is null (never a
    fabricated colour for a reading that doesn't exist), with a native
    hover tooltip (title=) carrying the full name, the anchor meaning,
    and this company's own justification + source period - "no
    justification may be unreachable" is also satisfied on phones (no
    hover) by the row's own tap-expand detail below, which shows the
    exact same text."""
    label = _t(f"dim_{key}", lang)
    if score is None:
        color, bg, text = "#5b7290", "#1a2332", "—"
    else:
        band = _SCORE_BAND_COLOR[score]
        color = compounder_ui._CP_COLOR_TEXT[band]
        bg = compounder_ui._CP_COLOR_FILL[band]
        text = str(score)
    tooltip = html.escape(_dimension_tooltip_text(key, dim, lang))
    return (
        "<span title='" + tooltip + "' "
        "style='display:inline-flex;align-items:center;gap:4px;border-radius:8px;"
        f"padding:3px 8px;margin:2px 4px 2px 0;font-size:11px;background:{bg};color:{color};"
        "font-weight:700;cursor:help;'>"
        f"{html.escape(label)} <span style='font-family:ui-monospace,Menlo,SFMono-Regular,monospace;'>"
        f"{html.escape(text)}</span></span>"
    )


def _sentiment_chip_html(psychology, lang):
    """Free display chip (task's own words: "never scored") - the
    site's own real Psychology reading collapsed to fearful/neutral/
    greedy. Neutral gets no colour tint at all (the site's own visual
    convention for "nothing notable" - see _CP_COLOR_TEXT's own
    red/amber/green/blue vocabulary, which has no neutral entry by
    design); fearful/greedy reuse the existing blue/amber tokens."""
    bucket = _sentiment_bucket(psychology)
    if bucket is None:
        return ""
    band = _SENTIMENT_COLOR[bucket]
    if band:
        color = compounder_ui._CP_COLOR_TEXT[band]
        bg = compounder_ui._CP_COLOR_FILL[band]
        border = f"border:1px solid {color};"
    else:
        color, bg, border = "#8aa0b8", "#141d30", "border:1px solid #263654;"
    return (
        "<span style='display:inline-flex;align-items:center;border-radius:999px;padding:2px 9px;"
        f"margin-left:6px;font-size:11px;font-weight:700;background:{bg};{border}color:{color};'>"
        f"{html.escape(_t(f'sentiment_{bucket}', lang))}</span>"
    )


def _tradability_chip_html(spread_pct, lang):
    return (
        "<span style='display:inline-flex;align-items:center;gap:4px;border-radius:999px;"
        "padding:2px 9px;margin-left:6px;font-size:11px;font-weight:700;background:#2d1420;"
        f"border:1px solid #7f1d3a;color:{compounder_ui._CP_COLOR_TEXT['red']};'>"
        f"{html.escape(_t('tradability_chip', lang, pct=f'{spread_pct:.1f}'))}</span>"
    )


def _shelf_chip_html(text, bg, border, color):
    """One bottom-shelf chip (point 3) - two distinct variants, exact
    hex values from the owner-approved mock's own .chipn (AWAITING)
    and .chipw (NOT RATED) classes."""
    return (
        "<span style='display:inline-flex;align-items:center;border-radius:999px;padding:1px 9px;"
        f"font-size:10.5px;font-weight:700;background:{bg};border:1px solid {border};color:{color};'>"
        f"{html.escape(text)}</span>"
    )


def _stale_valuation_chip_html(row, lang):
    """Top 100 selection freshness fix (30 Sep 2026, owner-directed):
    a small muted chip - "valuation N days old" - next to Value Score
    when this row's stale_valuation flag is set (top100_engine.
    select_top100_pool() couldn't find a candidate fresher than
    POOL_MAX_FULL_SCAN_AGE_DAYS for this ticker). Reuses the same
    muted grey-blue AWAITING chip family (not the amber NOT-RATED
    family - this is a freshness disclosure, not a quality verdict).
    Never hides the row; "" (no chip) when stale_valuation isn't set
    or generated_at is missing/unparseable."""
    if not row.get("stale_valuation"):
        return ""
    gen_raw = row.get("generated_at")
    if not gen_raw:
        return ""
    try:
        gen_dt = _dt.datetime.fromisoformat(gen_raw)
    except ValueError:
        return ""
    age_days = int((_dt.datetime.now(_dt.timezone.utc) - gen_dt).total_seconds() // 86400)
    return _shelf_chip_html(_t("stale_valuation_chip", lang, n=age_days), *_SHELF_CHIP_AWAITING)


def _dcf_unreliable_chip_html(row, lang):
    """DCF-unreliable pool exclusion (1 Oct 2026, owner-directed, Part
    B finding) - defensive chip. top100_engine.select_top100_pool()'s
    own per-row exclusion (plus the loud assertion right before
    top100_store.save_pool()) should make a DCF-unreliable row
    unreachable from a FRESH selection, but a row saved by an OLDER
    nightly run (before this fix existed) can still be sitting in
    top100_pool until the NEXT selection replaces it - so this is
    re-derived here from the row's own intrinsic_value/price
    (resolver_engine.dcf_looks_unreliable(), the exact
    DCF_SANITY_MULTIPLE=3.0x check nightly_scan.py's "DCF Unreliable"
    field is built from) rather than trusting a raw flag that was
    never carried into the curated row shape. Amber (NOT-RATED chip
    family) - this is a data-quality warning, not a freshness
    disclosure like the muted stale-valuation chip above."""
    if not resolver_engine.dcf_looks_unreliable(row.get("intrinsic_value"), row.get("price")):
        return ""
    bg, border, color = _SHELF_CHIP_NOT_RATED
    tooltip = _t("dcf_unreliable_tooltip", lang)
    return (
        "<span title='" + html.escape(tooltip) + "' style='display:inline-flex;align-items:center;"
        f"border-radius:999px;padding:1px 9px;font-size:10.5px;font-weight:700;"
        f"background:{bg};border:1px solid {border};color:{color};cursor:default;'>"
        f"{html.escape(_t('dcf_unreliable_chip', lang))}</span>"
    )


# TASK 37 (Director-directed, 6 Nov 2026, ADBE case): a distinct green
# chip family for "admitted by the high-quality exception" - never the
# amber NOT-RATED family above (that's the data-quality warning this
# chip is additive to, not a replacement for it) and never the purple
# support-chip family (TASK 36, a different task entirely) below.
_SHELF_CHIP_QUALITY_EXCEPTION = ("#0f2a1f", "#1f6b45", "#4ade80")


def _quality_exception_chip_html(row, lang):
    """TASK 37's own card chip - "Admitted: high quality + moat
    (valuation > 3x price)" (EN+ES). row["quality_exception_admitted"]
    is a stored top100_pool column (top100_store.save_pool()), only
    ever truthy when top100_engine.top200_quality_exception_live() was
    ON at selection time AND this row passed top100_engine._quality_
    exception_admits() - so this chip is itself gated by the SAME
    TOP200_QUALITY_EXCEPTION_LIVE switch, one level removed (through
    what actually got persisted), never a second env read here.
    Additive to _dcf_unreliable_chip_html() above, never a replacement
    for it - the Director's own explicit "keeps its warning visible"
    instruction, so both chips show side by side on an admitted row."""
    if not row.get("quality_exception_admitted"):
        return ""
    bg, border, color = _SHELF_CHIP_QUALITY_EXCEPTION
    return (
        "<span style='display:inline-flex;align-items:center;"
        f"border-radius:999px;padding:1px 9px;font-size:10.5px;font-weight:700;"
        f"background:{bg};border:1px solid {border};color:{color};cursor:default;'>"
        f"{html.escape(_t('quality_exception_chip', lang))}</span>"
    )


_MONTH_ABBR_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_MONTH_ABBR_ES = ["ene", "feb", "mar", "abr", "may", "jun",
                   "jul", "ago", "sep", "oct", "nov", "dic"]


def _month_year_str(date_obj, lang):
    """"Nov 2025" (EN) / "nov 2025" (ES, lowercase - Spanish month-name
    convention) for a date. This codebase has no existing locale-aware
    month formatter (every strftime elsewhere is English-only, via
    Python's C locale) - TASK 36's support chip needs its own small
    EN/ES abbreviation map. "" (never raises) for a None date."""
    if date_obj is None:
        return ""
    months = _MONTH_ABBR_ES if lang == "es" else _MONTH_ABBR_EN
    return f"{months[date_obj.month - 1]} {date_obj.year}"


def _full_date_str(date_obj, lang):
    """"4 Mar 2026" / "4 mar 2026" - the same "D Mon YYYY" shape as
    every other date in this codebase, for the support chip's own
    hover-tooltip "week of <D Mon YYYY>" detail. "" for a None date."""
    if date_obj is None:
        return ""
    months = _MONTH_ABBR_ES if lang == "es" else _MONTH_ABBR_EN
    return f"{date_obj.day} {months[date_obj.month - 1]} {date_obj.year}"


def _support_chip_live():
    """TOP200_SUPPORT_CHIP_LIVE gate (TASK 36, Director-directed, 6 Nov
    2026, test stage - owner approval before go-live): unset/"0" - the
    owner alone sees the support chip, every other viewer sees today's
    card with no chip at all; "1" - live for everyone. Same shape as
    _recent_badge_live() above - the owner flips this on Railway by
    hand after reviewing test-stage results; this task never sets it."""
    return os.environ.get("TOP200_SUPPORT_CHIP_LIVE", "0").strip() == "1"


# Support-chip colours (TASK 36, owner-approved mock): purple for a
# real, surviving weekly pivot-low floor under price; orange for "no
# support below" (the lowest-since fallback) - two distinct read-at-a-
# glance verdicts, built on the same pill shape every other shelf chip
# in this module uses.
_SHELF_CHIP_SUPPORT = ("#241a33", "#5b3f8f", "#c9a7f5")
_SHELF_CHIP_NO_SUPPORT = ("#33230f", "#8a5a10", "#fbbf24")


def _support_chip_html(row, lang):
    """TASK 36's own card chip - the owner's TradingView weekly pivot-
    low (3,3) support levels, DISPLAY ONLY (never read by any score or
    selection anywhere in this codebase - support_levels_store.py's
    own docstring repeats that same promise). Gated exactly like the
    Director's own TEST GATE instruction: closed TOP200_SUPPORT_CHIP_
    LIVE + a non-owner viewer = "" (no chip at all, not a placeholder).
    Reads support_levels_store.get(ticker) directly - the same simple,
    self-contained per-row disk lookup _tradability_spread_pct() above
    already establishes as this module's precedent, rather than a
    precomputed map threaded through every tab function.

    Two variants, exact wording from the Director's own approved mock:
      purple  "Support Nov 2025 · A$12.40 · +3% above · -41% from
               12-month high"
      orange  "No support below - lowest since Mar 2020 · -58% from
               12-month high"
    "" when there is no stored entry for this ticker at all (cold, or
    not currently a Top 200 pool/ASX-extension member)."""
    if not (_support_chip_live() or _is_owner_for_refresh()):
        return ""
    entry = support_levels_store.get(row["ticker"])
    if not entry:
        return ""

    symbol = compounder_ui._currency_symbol_for_ticker(row["ticker"])
    drop = entry.get("drop_from_12m_high")
    drop_suffix = _t("support_drop_suffix", lang, drop=f"{drop:.0f}") if drop is not None else ""

    if entry.get("has_support"):
        price_str = compounder_ui._fmt_money(entry.get("support_price"), symbol)
        pct_above = entry.get("pct_above_support") or 0.0
        # TASK 52 (Director-directed, 12 Nov 2026): a separate chip
        # template (not string surgery on the plain one) so each
        # language keeps its own natural word order for the inserted
        # flag - see support_levels_engine.compute_support_levels()'s
        # own docstring for what "5y+ low" means and why it can only
        # ever be a flag, never a corrected date.
        if entry.get("support_is_5y_low"):
            text = _t(
                "support_chip_5y_low", lang,
                month_year=_month_year_str(entry.get("support_date"), lang),
                price=price_str, flag=_t("support_5y_low_flag", lang),
                pct_above=f"{pct_above:.0f}",
            ) + drop_suffix
        else:
            text = _t(
                "support_chip", lang,
                month_year=_month_year_str(entry.get("support_date"), lang),
                price=price_str, pct_above=f"{pct_above:.0f}",
            ) + drop_suffix
        bg, border, color = _SHELF_CHIP_SUPPORT
        if entry.get("next_support_price") is not None:
            next_support = (
                compounder_ui._fmt_money(entry.get("next_support_price"), symbol)
                + f" ({_month_year_str(entry.get('next_support_date'), lang)})"
            )
            if entry.get("next_support_is_5y_low"):
                next_support += f" · {_t('support_5y_low_flag', lang)}"
        else:
            next_support = "—"
        tooltip = _t(
            "support_tooltip", lang,
            price=compounder_ui._fmt_money(row.get("price"), symbol),
            support=price_str,
            support_date=_full_date_str(entry.get("support_date"), lang),
            next_support=next_support,
        )
    else:
        text = _t(
            "no_support_chip", lang,
            month_year=_month_year_str(entry.get("lowest_since_date"), lang),
        ) + drop_suffix
        bg, border, color = _SHELF_CHIP_NO_SUPPORT
        tooltip = _t(
            "no_support_tooltip", lang,
            price=compounder_ui._fmt_money(row.get("price"), symbol),
            lowest_since_date=_month_year_str(entry.get("lowest_since_date"), lang),
            lowest_since=compounder_ui._fmt_money(entry.get("lowest_since_price"), symbol),
        )

    return (
        "<span title='" + html.escape(tooltip) + "' style='display:inline-flex;align-items:center;"
        f"border-radius:999px;padding:1px 9px;font-size:10.5px;font-weight:700;"
        f"background:{bg};border:1px solid {border};color:{color};cursor:default;'>"
        f"{html.escape(text)}</span>"
    )


def _drop_chip_live():
    """TOP200_DROP_CHART_LIVE gate (TASK 39, Director-directed, 8 Nov
    2026, test stage - owner approval before go-live): same shape as
    _support_chip_live() above - unset/"0" = owner-only (the admin
    preview still sees it), "1" = live for everyone. This task never
    sets it; the owner flips it on Railway by hand after reviewing the
    test report."""
    return os.environ.get("TOP200_DROP_CHART_LIVE", "0").strip() == "1"


# TASK 39 drop-chip colour - a distinct red/rose pill (orange is
# already the "no support" chip's colour, purple the "has support"
# chip's) so the drop chip reads as its own, third signal at a glance.
_SHELF_CHIP_DROP = ("#331a1a", "#8f3f3f", "#f5a7a7")


def _drop_chip_html(row, lang):
    """TASK 39's own card chip - "{drop}% from {month_year} peak (3y
    high)" - shown ONLY when drop_chip_engine.compute_peak_and_drop()'s
    own "chip_shown" is True (the Director's own exact rule: "show the
    drop chip only if drop <= -20%. Otherwise show nothing for the
    drop."). A SEPARATE pill from _support_chip_html()'s own string
    (not textually concatenated with it) - the two land as sibling
    pills in the SAME support_row_html row in _render_row(), which
    reads the same "X · Y" at a glance the Director's own example text
    shows without merging two independently-gated strings into one.
    "" in every other case (gated off for this viewer, no stored entry,
    or chip_shown is False) - never a placeholder."""
    if not (_drop_chip_live() or _is_owner_for_refresh()):
        return ""
    entry = drop_chip_store.get(row["ticker"])
    if not entry or not entry.get("chip_shown"):
        return ""

    symbol = compounder_ui._currency_symbol_for_ticker(row["ticker"])
    drop = entry.get("drop_pct") or 0.0
    peak_price_str = compounder_ui._fmt_money(entry.get("peak_price"), symbol)
    price_str = compounder_ui._fmt_money(entry.get("current_price"), symbol)
    text = _t(
        "drop_chip", lang,
        drop=f"{drop:.0f}",
        month_year=_month_year_str(entry.get("peak_date"), lang),
    )
    tooltip = _t(
        "drop_tooltip", lang,
        peak_price=peak_price_str,
        peak_date=_full_date_str(entry.get("peak_date"), lang),
        price=price_str,
        drop=f"{drop:.0f}",
    )
    bg, border, color = _SHELF_CHIP_DROP
    return (
        "<span title='" + html.escape(tooltip) + "' style='display:inline-flex;align-items:center;"
        f"border-radius:999px;padding:1px 9px;font-size:10.5px;font-weight:700;"
        f"background:{bg};border:1px solid {border};color:{color};cursor:default;'>"
        f"{html.escape(text)}</span>"
    )


# TASK 39 mini chart geometry - small enough to sit inline on a card
# without pushing other content around; padding leaves headroom for
# the peak/support labels drawn just above/below their dashed lines.
_DROP_CHART_WIDTH = 280
_DROP_CHART_HEIGHT = 64
_DROP_CHART_PAD_X = 4
_DROP_CHART_PAD_TOP = 14
_DROP_CHART_PAD_BOTTOM = 14


def _drop_chart_svg_html(row, lang):
    """TASK 39's own mini inline SVG chart: a small 3-year weekly-close
    line, a dashed green peak line + label, a dashed purple support
    line + label (support_levels_store's own entry - omitted entirely
    when there's no support below, per the spec), and a dot + label at
    today's price. Pure presentation over ALREADY-STORED values
    (drop_chip_store.get()'s own "series", computed once a night in
    support_levels_job.py) - no network call and no recompute at
    render time, per the Director's own "Lightweight: NO network calls
    at page render... Render from stored values only" rule.

    "" when gated off for this viewer, there's no stored entry, the
    peak is flagged implausible (TASK 53 - see below), or the series
    has fewer than 2 points to draw a line from - never a broken/empty
    chart. Shown whenever there's a stored entry with a real series,
    independent of chip_shown - the Director's spec gates the CHART by
    TOP200_DROP_CHART_LIVE alone, not by the same -20% threshold that
    gates the text chip. The ONE exception is "peak_implausible"
    (TASK 53): that flag means the series itself still has a still-
    unrepaired pence data point in it, not just a bad peak line, so
    the chart is suppressed entirely rather than drawn from data
    that's known to still be wrong."""
    if not (_drop_chip_live() or _is_owner_for_refresh()):
        return ""
    entry = drop_chip_store.get(row["ticker"])
    if not entry:
        return ""
    # TASK 53 (Director-directed, 13 Nov 2026, RR.L live case): an
    # implausible peak (compute_peak_and_drop()'s own "peak_implausible"
    # flag) means the SERIES ITSELF still has a still-unrepaired pence
    # data point in it, not just a bad peak line - the whole chart's own
    # y-axis would still be built from that corrupted value even with
    # the text chip already suppressed above. Never drawn in that case,
    # same "don't show data we know is still wrong" rule as the chip.
    if entry.get("peak_implausible"):
        return ""
    series = entry.get("series") or []
    if len(series) < 2:
        return ""

    symbol = compounder_ui._currency_symbol_for_ticker(row["ticker"])
    peak_price = entry.get("peak_price")
    current_price = entry.get("current_price")

    support_entry = support_levels_store.get(row["ticker"])
    support_price = None
    support_date = None
    if support_entry and support_entry.get("has_support"):
        support_price = support_entry.get("support_price")
        support_date = support_entry.get("support_date")

    y_values = [c for _, c in series]
    if peak_price is not None:
        y_values.append(peak_price)
    if support_price is not None:
        y_values.append(support_price)
    y_min, y_max = min(y_values), max(y_values)
    if y_max == y_min:
        y_max = y_min + 1.0  # avoid a divide-by-zero flatline on a dead-flat series

    w, h = _DROP_CHART_WIDTH, _DROP_CHART_HEIGHT
    pad_x = _DROP_CHART_PAD_X
    top, bottom = _DROP_CHART_PAD_TOP, h - _DROP_CHART_PAD_BOTTOM
    n = len(series)

    def _x(i):
        return pad_x + (i / (n - 1)) * (w - 2 * pad_x) if n > 1 else pad_x

    def _y(price):
        return bottom - ((price - y_min) / (y_max - y_min)) * (bottom - top)

    points = " ".join(f"{_x(i):.1f},{_y(c):.1f}" for i, (_, c) in enumerate(series))
    parts = [
        f"<svg width='{w}' height='{h}' viewBox='0 0 {w} {h}' style='display:block;margin-top:4px;'>",
        f"<polyline points='{points}' fill='none' stroke='#5a7fb8' stroke-width='1.6'/>",
    ]

    if peak_price is not None:
        py = _y(peak_price)
        label = (
            f"{compounder_ui._fmt_money(peak_price, symbol)} "
            f"({_month_year_str(entry.get('peak_date'), lang)})"
        )
        parts.append(
            f"<line x1='{pad_x}' y1='{py:.1f}' x2='{w - pad_x}' y2='{py:.1f}' "
            "stroke='#4ade80' stroke-width='1' stroke-dasharray='3,3'/>"
        )
        parts.append(
            f"<text x='{pad_x}' y='{max(py - 3, 9):.1f}' font-size='8' fill='#4ade80'>"
            f"{html.escape(label)}</text>"
        )

    if support_price is not None:
        sy = _y(support_price)
        label = (
            f"{compounder_ui._fmt_money(support_price, symbol)} "
            f"({_month_year_str(support_date, lang)})"
        )
        parts.append(
            f"<line x1='{pad_x}' y1='{sy:.1f}' x2='{w - pad_x}' y2='{sy:.1f}' "
            "stroke='#c9a7f5' stroke-width='1' stroke-dasharray='3,3'/>"
        )
        parts.append(
            f"<text x='{pad_x}' y='{min(sy + 10, h - 2):.1f}' font-size='8' fill='#c9a7f5'>"
            f"{html.escape(label)}</text>"
        )

    if current_price is not None:
        cx, cy = _x(n - 1), _y(current_price)
        cur_label = compounder_ui._fmt_money(current_price, symbol)
        parts.append(f"<circle cx='{cx:.1f}' cy='{cy:.1f}' r='2.6' fill='#e7ecf5'/>")
        parts.append(
            f"<text x='{max(cx - 40, pad_x):.1f}' y='{max(cy - 6, 9):.1f}' font-size='8' "
            f"fill='#e7ecf5' text-anchor='end'>{html.escape(cur_label)}</text>"
        )

    parts.append("</svg>")
    return "".join(parts)


# TASK 44 item 10 cross-list chip colour (Director-directed, 11 Nov
# 2026) - a distinct blue/cyan, never the support chip's purple
# (_SHELF_CHIP_SUPPORT) or the drop chip's red/rose (_SHELF_CHIP_DROP),
# since all three can land on the same row 3.
_SHELF_CHIP_CROSS_LIST = ("#0f2433", "#3f7a8f", "#7ad9f5")


def _cross_list_chip_html(kind, rank, lang):
    """TASK 44 item 10 (Director-directed, 11 Nov 2026): the small
    "★ Also on Quality on sale · #<rank>" / "★ Also in Top 200 ·
    #<rank>" pill shown on row 3 (the support/drop row), right after
    the drop chip - never merged into that chip's own string, a
    sibling pill in the same flex container (same convention
    _drop_chip_html() uses next to _support_chip_html()).

    `kind` is "quality_on_sale" (rendered on a Top 200 card whose
    ticker also qualifies for "Quality on sale" - `rank` is the
    ticker's 1-based position in top100_engine.quality_on_sale_
    candidates()'s own already-ranked list, TASK 44 item 9's Research-
    Score-descending order) or "top_200" (rendered on a "Quality on
    sale" card whose ticker is also a current Top 200 POOL member -
    `rank` is the SAME global Value Score rank the "TOP 200 · #<n>"
    origin badge already shows, from _global_value_score_ranks()).

    Gated the same way as the rest of TASK 44's "Quality on sale"
    work: the caller only ever builds a non-empty rank map (and so
    only ever calls this) while TOP200_QUALITY_ON_SALE_LIVE is on or
    the viewer is the owner - this function itself has no gate of its
    own, matching every other chip builder's "caller decides whether
    to call me" convention."""
    key = "cross_list_also_on_sale_chip" if kind == "quality_on_sale" else "cross_list_also_in_top200_chip"
    text = _t(key, lang, rank=rank)
    bg, border, color = _SHELF_CHIP_CROSS_LIST
    return (
        "<span style='display:inline-flex;align-items:center;"
        f"border-radius:999px;padding:1px 9px;font-size:10.5px;font-weight:700;"
        f"background:{bg};border:1px solid {border};color:{color};cursor:default;'>"
        f"{html.escape(text)}</span>"
    )


_NEAR_CUTOFF_GAP_CHIP_STYLE = ("#1a2333", "#2a3f63", "#7f95b3")


def _near_cutoff_gap_chip_html(gap, lang):
    """TASK 48 part B (Director-directed, 12 Nov 2026) - the "Near the
    cut-off" tab's own gap-to-cut-off pill (e.g. "-0.2 below cut-off"),
    rendered on row 3 (the support/drop/cross-list row) via _render_
    row()'s own `near_cutoff_gap_html` param - a sibling pill in the
    same flex container, same muted informational style as the
    "previous rubric"/AWAITING chip family (this is a plain fact about
    the card's own score, not a verdict). `gap` is near_cutoff_
    candidates()'s own "gap_to_cutoff" (cut-off minus Value Score,
    always >= 0 - displayed here as a negative number, "X below cut-
    off", matching the Director's own exact wording)."""
    text = _t("near_cutoff_gap_chip", lang, gap=f"{gap:.1f}")
    bg, border, color = _NEAR_CUTOFF_GAP_CHIP_STYLE
    return (
        "<span style='display:inline-flex;align-items:center;"
        f"border-radius:999px;padding:1px 9px;font-size:10.5px;font-weight:700;"
        f"background:{bg};border:1px solid {border};color:{color};cursor:default;'>"
        f"{html.escape(text)}</span>"
    )


def _near_cutoff_compact_row_html(cand, lang):
    """TASK 83 item 4 (Director-directed, 28 Nov 2026, CIG case) - a
    one-line row for a near-cut-off candidate with no rated score_row
    (never scored at all, or NOT RATED) - _render_near_cutoff_tab()'s
    own replacement for silently skipping these. `cand` is one of
    top100_engine.near_cutoff_candidates()'s own "candidates" entries
    (ticker/value_score/gap_to_cutoff) - no enriched score_row needed,
    since there's nothing scored to show. Same gap chip the full
    _render_row() card uses (_near_cutoff_gap_chip_html()), plus a
    plain "not yet rated" label - never a dimension-chip card."""
    ticker = cand["ticker"]
    return (
        "<div style='display:flex;align-items:center;gap:10px;padding:7px 0;"
        "border-bottom:1px solid #14243d;flex-wrap:nowrap;overflow-x:auto;'>"
        f"<a href='/deep-dive?ticker={html.escape(ticker)}' target='_self' "
        "style='color:#2dd4bf;font-weight:800;font-size:13px;text-decoration:none;"
        f"white-space:nowrap;'>{html.escape(ticker)}</a>"
        f"<span style='white-space:nowrap;color:#8aa0b8;font-size:12px;'>"
        f"{html.escape(_t('col_value_score', lang))}: "
        f"<b style='color:#e6edf5;'>{cand['value_score']:.1f}</b></span>"
        + _near_cutoff_gap_chip_html(cand["gap_to_cutoff"], lang)
        + f"<span style='white-space:nowrap;color:#7f95b3;font-size:11.5px;font-style:italic;'>"
        f"{html.escape(_t('near_cutoff_compact_not_rated', lang))}</span>"
        "</div>"
    )


def _finer_industry_by_ticker():
    """{ticker: industry_string} from compounder_data.json's own hand-
    researched coverage (build_compounder_data.py) - Andrew's finer-
    grained industry classification where he's covered a ticker, read
    the SAME way research_snapshot_render._load_research_data() and
    app.py's own coverage-industry lookups (e.g. app.py's Research page
    opener card) already do: a cached JSON file on the Railway Volume,
    no live fetch, direct ticker-string lookup with no case-forcing
    (matching every existing caller of this data). {} when the file
    doesn't exist yet (a fresh volume before the first admin rebuild)
    or is malformed - never raises, a ticker simply gets no finer-
    industry refinement rather than an error."""
    try:
        import research_snapshot_render
        data = research_snapshot_render._load_research_data()
        tickers = (data or {}).get("tickers") or {}
        return {t: (info or {}).get("industry") for t, info in tickers.items()}
    except Exception:
        return {}


def _industry_tag_html(sector, finer_industry):
    """Top 100 Commit 5 (25 Sep 2026, owner-reported, industry mock):
    the small uppercase muted-slate industry tag - `sector` from the
    pool row (top100_engine.select_top100_pool()'s own "Sector" read,
    ultimately the nightly scan's cached value), refined with `finer_
    industry` (compounder_data.json's own hand-researched value, or
    None where Andrew hasn't covered this ticker) when both are known
    and actually differ. Cached data only - no live fetch, and never
    enters composite_score() or any dimension - display-only, same
    status as the sentiment/tradability chips. Returns "" (renders
    nothing) when NEITHER is known, per the task's own explicit "a
    ticker with no sector on file simply shows no tag" instruction."""
    sector = (sector or "").strip()
    # TASK 139 PART A (Director-directed, owner-approved, 31 Dec
    # 2026): defensive - every REAL caller already passes a per-
    # ticker string (or None) here (_finer_industry_by_ticker()
    # itself returns a {ticker: str} dict, never the value this
    # function expects), but a caller that forgets its own .get
    # (ticker) lookup and passes the WHOLE dict through by mistake
    # used to crash here (dict has no .strip()) - treated the same as
    # "not known" instead, never a page crash over a display-only tag.
    finer_industry = (finer_industry or "").strip() if isinstance(finer_industry, str) else ""
    if finer_industry and sector and finer_industry.lower() != sector.lower():
        label = f"{sector} — {finer_industry}"
    elif finer_industry:
        label = finer_industry
    elif sector:
        label = sector
    else:
        return ""
    return (
        "<span style='display:inline-block;background:#0e1930;border:1px solid #2a3f63;"
        "color:#7f95b3;border-radius:6px;padding:1px 9px;font-size:10.5px;"
        "letter-spacing:.05em;text-transform:uppercase;font-weight:600;'>"
        f"{html.escape(label)}</span>"
    )


# -----------------------------------------------------------------
# Top 20 Australia guaranteed-twenty (25 Sep 2026, owner-approved
# mock, "top20_australia_extended_mock.html") - origin badges. Exact
# colour tokens from the mock's own .src.pool (teal) and .src.ext
# (violet) classes.
# -----------------------------------------------------------------

def _global_value_score_ranks(pool):
    """{ticker: 1-based rank} by Value Score descending across the
    FULL global pool (all 100, currency-agnostic) - the number the
    teal "TOP 200 · #<n>" badge shows (point 3's own "global rank
    #<n>" wording), independent of whatever sort view the Australia
    tab itself is currently using."""
    ranked = sorted(pool, key=lambda r: (-(r["value_score"] or 0), r["ticker"]))
    return {r["ticker"]: i for i, r in enumerate(ranked, start=1)}


def _origin_pool_badge_html(rank, lang):
    tooltip = html.escape(_t("origin_pool_tooltip", lang, rank=rank))
    label = html.escape(_t("origin_pool_badge", lang, rank=rank))
    return (
        f"<span title='{tooltip}' style='display:inline-flex;align-items:center;gap:5px;"
        "border-radius:999px;padding:1px 10px;font-size:10.5px;font-weight:700;cursor:default;"
        "background:#0e2a26;border:1px solid #14532d;color:#34d399;'>"
        f"{label}</span>"
    )


def _origin_extension_badge_html(lang):
    tooltip = html.escape(_t("origin_extension_tooltip", lang))
    label = html.escape(_t("origin_extension_badge", lang))
    return (
        f"<span title='{tooltip}' style='display:inline-flex;align-items:center;gap:5px;"
        "border-radius:999px;padding:1px 10px;font-size:10.5px;font-weight:700;cursor:default;"
        "background:#1d1530;border:1px solid #5b3fa8;color:#b7a3f0;'>"
        f"{label}</span>"
    )


# -----------------------------------------------------------------
# TASK 30 (Director-directed, 4 Nov 2026, Part A) - "Recently added"
# badge: shown on any Top 200 card (incl. an ASX-extension row) whose
# CURRENT continuous run in the pool started within the last
# _RECENT_BADGE_WINDOW_DAYS calendar days of today's own Brisbane
# date. "Continuous" is based on top100_store.current_streak_start_
# dates() - consecutive STORED SELECTION RUNS, never calendar-day
# arithmetic - see that function's own docstring for why (Part A2: a
# night the selection didn't run must never reset every current
# member's streak and badge the whole list).
# -----------------------------------------------------------------
_RECENT_BADGE_WINDOW_DAYS = 7


def _today_brisbane():
    """Today's date in Australia/Brisbane (fixed UTC+10, no DST) -
    same formula app.py's own _ledger_today_brisbane() already uses;
    duplicated rather than imported (app.py imports this module, not
    the other way around - importing it back would be circular)."""
    return (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(hours=10)).date()


def _recent_badge_date_label(as_of_str, lang):
    """"4 Nov" (EN) / "4 nov" (ES) - no year (the badge only ever
    shows for a date within the last _RECENT_BADGE_WINDOW_DAYS days).
    Reuses compounder_ui._MONTH_ABBR, this codebase's own hand-built
    month-abbreviation table (never strftime's locale machinery, and
    never locale.setlocale() - that mutates process-wide state, which
    would corrupt every OTHER concurrent Streamlit session's own
    formatting on a shared multi-tenant server - same reasoning
    compounder_ui._format_snapshot_datetime() already documents)
    rather than a second, independently-typed copy."""
    d = _dt.datetime.strptime(as_of_str, "%Y-%m-%d").date()
    mo = compounder_ui._MONTH_ABBR[lang][d.month - 1]
    return f"{d.day} {mo}"


def _recent_added_badge_html(as_of_str, lang):
    """The "Recently added · <D Mon>" pill - same pill shape as
    _origin_pool_badge_html()/_origin_extension_badge_html() above,
    its own blue "new" colour (#5ed3f0 - this site's existing ticker-
    link accent, reused rather than a fresh arbitrary hex) - distinct
    from the green pool-rank/violet extension/amber awaiting/red
    alert chips already in use, since this badge means something
    different from all four: a neutral "this one's new here" note,
    never a ranking, origin, or warning."""
    date_label = _recent_badge_date_label(as_of_str, lang)
    label = html.escape(_t("recent_added_chip", lang, date=date_label))
    return (
        "<span style='display:inline-flex;align-items:center;gap:5px;"
        "border-radius:999px;padding:1px 10px;font-size:10.5px;font-weight:700;cursor:default;"
        "background:#132a3d;border:1px solid #1e4a6b;color:#5ed3f0;'>"
        f"{label}</span>"
    )


def _recent_badge_live():
    """TOP200_RECENT_BADGE_LIVE gate (Part A4): unset/"0" - the owner
    sees the badge, every other viewer sees today's page with no
    badge at all; "1" - live for everyone. Same shape as TOP20_
    FOREIGN_TAB_LIVE above (render_top100_page()'s own gate for the
    Foreign US-listed tab) - the owner flips this on Railway by hand
    after reviewing test-stage results; this task never sets it."""
    return os.environ.get("TOP200_RECENT_BADGE_LIVE", "0").strip() == "1"


def recent_badge_map(tickers, lang):
    """{ticker: badge_html} for every ticker in `tickers` whose
    current streak (top100_store.current_streak_start_dates()) started
    within the last _RECENT_BADGE_WINDOW_DAYS calendar days of today's
    own Brisbane date. {} (no badges at all, for anyone) when the
    TOP200_RECENT_BADGE_LIVE gate is closed AND the current viewer
    isn't the owner - computed ONCE per page render by the caller
    (render_top100_page()), same "load once, look up per row by
    ticker" convention _finer_industry_by_ticker() already uses, and
    passed down to every tab exactly like that dict already is."""
    if not tickers:
        return {}
    if not (_recent_badge_live() or _is_owner_for_refresh()):
        return {}
    starts = top100_store.current_streak_start_dates(list(tickers))
    cutoff = _today_brisbane() - _dt.timedelta(days=_RECENT_BADGE_WINDOW_DAYS - 1)
    out = {}
    for ticker, as_of_str in starts.items():
        try:
            as_of_date = _dt.datetime.strptime(as_of_str, "%Y-%m-%d").date()
        except ValueError:
            continue
        if as_of_date >= cutoff:
            out[ticker] = _recent_added_badge_html(as_of_str, lang)
    return out


def qos_recent_badge_map(tickers, lang):
    """TASK 61 (Director-directed, 15 Nov 2026): recent_badge_map()'s own
    exact shape, but against top100_store.current_qos_streak_start_
    dates() - the Quality on sale tab's OWN streak history - instead of
    current_streak_start_dates()'s Top 200 pool membership. The Director's
    own example (INTU: on Quality on sale for days, only just joined the
    Top 200 that night) is exactly why these two maps must stay separate;
    every other tab keeps using recent_badge_map() above, unchanged. Same
    gate (TOP200_RECENT_BADGE_LIVE / owner) and same _RECENT_BADGE_WINDOW_
    DAYS window as the Top 200 badge - the Director's own instruction was
    "same window, same gate", a new gate would be an un-asked-for change."""
    if not tickers:
        return {}
    if not (_recent_badge_live() or _is_owner_for_refresh()):
        return {}
    starts = top100_store.current_qos_streak_start_dates(list(tickers))
    cutoff = _today_brisbane() - _dt.timedelta(days=_RECENT_BADGE_WINDOW_DAYS - 1)
    out = {}
    for ticker, as_of_str in starts.items():
        try:
            as_of_date = _dt.datetime.strptime(as_of_str, "%Y-%m-%d").date()
        except ValueError:
            continue
        if as_of_date >= cutoff:
            out[ticker] = _recent_added_badge_html(as_of_str, lang)
    return out


# -----------------------------------------------------------------
# Director's TASK 7, final version (14 Oct 2026): one "Top 20" tab
# per new market in the public Top 200, built from the pool only - no
# extension, no extra scoring, no change to selection. Currency can't
# be reused for these (France/Germany/Netherlands all trade in EUR),
# so every new tab groups by peer_context.market_for(ticker) - the
# SAME function the Top 200 preview already uses, never a second,
# independently-derived country lookup.
# -----------------------------------------------------------------

# Continental Europe gets ONE tab ("Top 20 · Europe"), never a
# separate tab per country - defined here as the single place this
# grouping lives, so adding a future continental-European country
# market_for() starts returning is a one-line edit. United Kingdom is
# deliberately NOT in this set (it gets its own tab, same as Canada/
# Japan) - geographically in Europe, but the Director's own instruction
# names it alongside Canada/Japan as "every other market", not folded
# into the continental grouping.
_EUROPE_COUNTRIES = frozenset({
    "France", "Germany", "Netherlands", "Switzerland", "Sweden",
    # TASK 93 (Director-directed, 4 Dec 2026): Oslo All Share - "same
    # treatment as OMX Stockholm 30 everywhere" per the Director's own
    # instruction, same continental-Europe grouping as Sweden's own
    # entry above.
    "Norway",
})

# USA and Australia already have their own dedicated tabs (kept
# exactly as they are, per the task's own rule 1) - never duplicated
# here even though peer_context.market_for() also returns these two.
_EXISTING_TAB_MARKETS = frozenset({"USA", "Australia"})


def _market_i18n_slug(market):
    """"United Kingdom" -> "united_kingdom" - the i18n key suffix for
    this market's own country-name/demonym lookups below. "Europe"
    (the synthetic group label, never a real market_for() return
    value) slugs the same way, to "europe"."""
    return market.lower().replace(" ", "_")


def _new_market_tab_plan(enriched):
    """Rules 2-4: one (group_key, rows) pair per market actually
    present in the CURRENT pool, other than USA/Australia (their own
    tabs already exist) - continental Europe (_EUROPE_COUNTRIES)
    collapsed into one "Europe" bucket, every other market (Canada,
    United Kingdom, Japan, or any future non-European market) its own
    bucket, keyed by peer_context.market_for()'s own return value.
    Ordered by member count descending, ties broken by name (rule 4).
    A market with zero pool members never creates a bucket at all
    (rule 3's "gets no tab" falls out for free - nothing to iterate
    over). No market name is ever hand-listed here beyond the one
    _EUROPE_COUNTRIES/_EXISTING_TAB_MARKETS constants above - a brand
    new country market_for() starts recognising is picked up
    automatically, same promise top100_engine.is_top200_excluded()'s
    own derivation makes."""
    buckets = {}
    for row in enriched:
        market = peer_context.market_for(row["ticker"])
        if market in _EXISTING_TAB_MARKETS:
            continue
        key = "Europe" if market in _EUROPE_COUNTRIES else market
        buckets.setdefault(key, []).append(row)
    return sorted(buckets.items(), key=lambda kv: (-len(kv[1]), kv[0]))


def _market_display_name(market, lang):
    """This market's own translated country/group name - "France",
    "Europe", etc. - or, for a market not yet on file in i18n.py (a
    brand new country market_for() has just started returning), the
    raw market_for() string itself, verbatim - never the untranslated
    i18n key string i18n.t()'s own generic "missing -> the key itself"
    fallback would otherwise leak onto the page (see that function's
    own docstring)."""
    key = f"top100.country_{_market_i18n_slug(market)}"
    return i18n.t(key, lang) if key in i18n.EN else market


def _market_tab_label(group_key, lang):
    return _t("tab_market", lang, country=_market_display_name(group_key, lang))


def _market_export_key(group_key):
    """TASK 50 (Director-directed, 12 Nov 2026) - a filename-safe slug
    for a market tab's own Excel export (StocksDeepDive_<slug>_<date>.
    xlsx) - `group_key` is _new_market_tab_plan()'s own untranslated
    country/region key ("Canada", "United Kingdom", "Europe", ...),
    lowercased with spaces turned into underscores; never the
    translated tab label, which can carry accents/the "·" separator."""
    return group_key.lower().replace(" ", "_")


def _market_tab_country_badge_html(market, lang):
    """Rule 2a's "each Europe card shows its country" - the same
    compact chip style _render_row()'s own "also trades as" chip
    already uses (never a new colour family), labelled with this
    row's own market_for() country name. Only ever passed by the
    Europe tab - a single-country tab's own label already says which
    country every row is in, so no other tab needs a per-row badge."""
    label = html.escape(_market_display_name(market, lang))
    return (
        "<span style='display:inline-block;background:#0e1930;border:1px solid #2a3f63;"
        "color:#7f95b3;border-radius:6px;padding:1px 9px;font-size:10.5px;'>"
        f"{label}</span>"
    )


def _market_count_line(group_key, count, lang):
    """Rule 6's plain count line, shown when this market's own member
    count is under 20 - e.g. "12 Canadian companies are in this week's
    Top 200." / "N European companies are in this week's Top 200." A
    demonym ("top100.demonym_<slug>") is used when this group_key has
    one on file; a brand new market without one yet falls back to the
    plain "companies from <country>" phrasing (top100.market_count_
    line_generic) rather than a raw, untranslated i18n key leaking
    onto the page."""
    demonym_key = f"top100.demonym_{_market_i18n_slug(group_key)}"
    if demonym_key in i18n.EN:
        return _t("market_count_line", lang, count=count, demonym=i18n.t(demonym_key, lang))
    return _t("market_count_line_generic", lang, count=count,
               country=_market_display_name(group_key, lang))


def _render_top20_market_tab(enriched, lang, finer_industry, sort_mode, market_rows, group_key, filters=None,
                              recent_badge_map=None, quality_on_sale_rank_map=None):
    """Rule 5: those pool members, top 20 by the active sort and active
    filters, same card rendering as the USA tab (_render_top20_tab()) -
    rated-gated, no bottom shelf, no extension - `market_rows` is this
    market's own pre-grouped slice of the pool (_new_market_tab_plan()),
    filtered by country instead of currency. Rule 6: when this market's
    own member count (rated, before the 20-row cap) is under 20, the
    plain count line (_market_count_line()) is shown in ADDITION to
    every member present, never instead of them.

    `recent_badge_map` (TASK 30, Part A): {ticker: badge_html} - None/
    missing ticker renders no badge.

    `quality_on_sale_rank_map` (TASK 59, Director-directed, 14 Nov
    2026): see _render_top20_tab()'s own docstring - same param, same
    "None/empty renders no cross-list chip at all" default."""
    recent_badge_map = recent_badge_map or {}
    quality_on_sale_rank_map = quality_on_sale_rank_map or {}
    rows = _sort_and_gate_rated(market_rows, sort_mode)
    total = len(rows)
    rows = rows[:20]
    if not rows:
        st.caption(_t("empty_tab", lang))
        return
    ranked = _ranked_rows_after_filters(rows, filters)
    if not ranked:
        st.caption(_t("filter_no_matches", lang))
    else:
        for i, row in ranked:
            country_badge = (
                _market_tab_country_badge_html(peer_context.market_for(row["ticker"]), lang)
                if group_key == "Europe" else None
            )
            _qos_rank = quality_on_sale_rank_map.get(row["ticker"])
            _render_row(i, row, lang, finer_industry.get(row["ticker"]), sort_mode,
                        country_badge_html=country_badge,
                        recent_badge_html=recent_badge_map.get(row["ticker"]),
                        cross_list_chip_html=(
                            _cross_list_chip_html("quality_on_sale", _qos_rank, lang)
                            if _qos_rank is not None else None
                        ))
    if total < 20:
        st.caption(_market_count_line(group_key, total, lang))


def _tradability_spread_pct(ticker):
    """None if there's no recorded snapshot for `ticker`, or its
    latest recorded spread% otherwise - display-flag only (the task's
    own words: "read from quote_snapshot_store — display flag only"),
    never fed back into the composite or any other computed score."""
    latest = quote_snapshot_store.latest_snapshot(ticker)
    if not latest or latest.get("bid") is None or latest.get("ask") is None:
        return None
    return trading_cost_engine._recorded_spread_pct(latest["bid"], latest["ask"])


def _inversion_line_html(score_row, lang):
    """"⚠ Inversion: {scenario} — severity {n}/5" (task's own exact
    wording) - severities 1-3 muted grey, 4-5 in the site's red alert
    styling (_CP_COLOR_TEXT/_CP_COLOR_FILL['red'], same tokens the
    tradability chip already uses). "" for a NOT RATED row or one with
    no inversion data at all - "nothing invented" (top100_engine's own
    server-side null-enforcement is the real guarantee; this is a
    second, display-layer check on top of it)."""
    if not score_row or score_row.get("not_rated"):
        return ""
    scenario = score_row.get("inversion_scenario")
    severity = score_row.get("inversion_severity")
    if not scenario or severity is None:
        return ""
    text = html.escape(_t("inversion_line", lang, scenario=scenario, severity=severity))
    if severity >= _SEVERITY_ALERT_MIN:
        color, bg = compounder_ui._CP_COLOR_TEXT["red"], compounder_ui._CP_COLOR_FILL["red"]
        style = f"color:{color};background:{bg};border:1px solid {color};"
    else:
        style = "color:#8aa0b8;background:transparent;border:1px solid #263654;"
    return (
        f"<div style='{style}border-radius:8px;padding:6px 10px;margin-top:8px;font-size:12px;'>"
        f"{text}</div>"
    )


def _scored_date_suffix_html(score_row, lang):
    """The muted " · read {date}" stamp (or "" if there's no usable
    scored_at) - extracted from _headwind_line_html() (26 Sep 2026,
    RUBRIC_VERSION v4) so _competitive_landscape_html()'s one-foot-
    hurdle line can render the "same formatting/i18n" stamp the task
    requires without duplicating this logic; the two can never drift
    apart. "" whenever scored_at is missing or malformed - never
    renders today's date for an old/undated score, same rule
    _headwind_line_html() has always followed."""
    scored_at = score_row.get("scored_at")
    if not scored_at:
        return ""
    try:
        scored_dt = _dt.datetime.fromisoformat(scored_at)
    except ValueError:
        return ""
    date_text = i18n.format_date_dmy(scored_dt, lang)
    date_caption = html.escape(_t("headwind_date_caption", lang, date=date_text))
    return f" <span style='color:#5b7290;'>· {date_caption}</span>"


def _normalize_comment_period(text):
    """Trailing whitespace/period trim, then exactly one "." added back
    - the SAME double-period fix _headwind_line_html() applies to the
    headwind text, applied here to market_structure_comment/
    one_foot_comment too (RUBRIC_VERSION v4's own "apply the same
    trailing-period normalization" requirement) - a model comment
    ending in "." or ".." renders identically, with exactly one period.
    "" for a missing/empty comment (the caller only invokes this once
    it already knows the comment's own label is present, so this
    should never actually see one, but stays safe regardless)."""
    return html.escape((text or "").rstrip(" \t\n.")) + "."


def _headwind_line_html(score_row, lang):
    """"📉 Current headwind: {text}. · read {date}" (RUBRIC_VERSION v3,
    25 Sep 2026, owner-approved mock, "headwind_and_currency_risk_
    mock.html") - sits directly under the inversion box, blue-toned to
    visually separate "is happening" (the headwind) from the
    inversion's "could happen". "" for a NOT RATED row, a row with no
    headwind at all (score_row.get("current_headwind") is None - "no
    clearly identifiable headwind" is a permitted, honestly-empty
    answer, or the row predates RUBRIC_VERSION v3 entirely and the
    column is simply NULL - same rendering either way), or a row with
    a headwind but no scored_at timestamp (never renders today's date
    for an old score - exact task requirement).

    Double-period trim (26 Sep 2026, owner-reported): the model's own
    headwind text often already ends with its own "." (sometimes even
    "..") - naively appending " · read {date}" straight after it used
    to render as "...guidance.. · read 26 Sep 2026" on the live page.
    Trailing whitespace/periods are stripped from the text FIRST, then
    exactly one "." is rendered before the date suffix - so the visible
    line always ends the sentence with exactly one period, regardless
    of how the model's own text happened to end."""
    if not score_row or score_row.get("not_rated"):
        return ""
    headwind = score_row.get("current_headwind")
    if not headwind:
        return ""
    date_html = _scored_date_suffix_html(score_row, lang)
    label = html.escape(_t("headwind_label", lang))
    text = html.escape(headwind.rstrip(" \t\n."))
    return (
        "<div style='color:#9fb8d4;background:#0d1b2e;border:1px solid #1e3a5f;"
        "border-radius:9px;padding:8px 12px;margin-top:7px;font-size:12px;line-height:1.55;'>"
        f"📉 <b style='color:#7dd3fc;'>{label}</b> {text}.{date_html}</div>"
    )


_STRUCTURE_CHIP_STYLE = {
    "monopoly": ("#2a1a33", "#a855f7", "#d8b4fe"),
    "duopoly": ("#1a2333", "#38bdf8", "#7dd3fc"),
    "oligopoly": ("#0e2a26", "#14532d", "#34d399"),
    "competitive": ("#1a2333", "#2a3f63", "#8aa0b8"),
}
# Same green as the OLIGOPOLY structure chip above - the task gives an
# explicit hex for OLIGOPOLY but not for this "yes" chip, and reusing
# this box's own already-specified green is the most consistent choice
# within the same box family (rather than pulling in compounder_ui's
# separate score-chip green, a different visual context).
_ONE_FOOT_YES_STYLE = ("#0e2a26", "#14532d", "#34d399")
# The "no"/HIGH BAR chip's own hex (bg #2a2413, border #7c5e10, text
# #fbbf24) is IDENTICAL to _SHELF_CHIP_NOT_RATED below - reused by
# reference rather than duplicated.

# RUBRIC_VERSION v5 (30 Sep 2026, owner-approved mock, "mock_top100_v5_
# munger_line.html") - munger_quality reuses the MONOPOLY chip's purple
# for "yes" and the COMPETITIVE chip's grey for "no" (task's own "purple
# family"/"competitive-grey family" wording); big_wave reuses the
# DUOPOLY chip's blue for "tailwind", the COMPETITIVE chip's grey for
# "flat", and _SHELF_CHIP_NOT_RATED's amber for "headwind" (task's own
# "blue family (duopoly chip hex)"/"amber family (HIGH BAR hex)"
# wording) - all by reference to the existing families above, none
# duplicated.
_MUNGER_YES_STYLE = _STRUCTURE_CHIP_STYLE["monopoly"]
_MUNGER_NO_STYLE = _STRUCTURE_CHIP_STYLE["competitive"]
_BIG_WAVE_TAILWIND_STYLE = _STRUCTURE_CHIP_STYLE["duopoly"]
_BIG_WAVE_FLAT_STYLE = _STRUCTURE_CHIP_STYLE["competitive"]


def _competitive_landscape_html(score_row, lang):
    """"Competitive landscape" box (RUBRIC_VERSION v4, 26 Sep 2026,
    owner-approved mock, "top100_v4_market_structure_onefoot_mock.
    html"; two more lines added under RUBRIC_VERSION v5, 30 Sep 2026,
    owner-approved mock, "mock_top100_v5_munger_line.html") - sits
    between the inversion box and the headwind box, same border/
    typography family as the headwind box. FOUR INDEPENDENT verdicts,
    rendered top to bottom in this fixed order: market_structure ->
    munger_quality ("Business quality") -> big_wave ("Big wave to
    ride") -> one_foot_hurdle ("Easy decision?") - any of which may be
    absent; renders only the line(s) actually present, joined by a
    line break. "" when NONE is present, which covers three cases
    identically: the model declined all four, this is a NOT RATED row,
    or this is a previous-rubric FALLBACK score (a v4-and-earlier row
    has no v5 munger_quality/big_wave columns at all, and a v3-and-
    earlier row has none of the four - both simply read None) - a
    reader should never see this box on an analysis that predates
    these questions existing.

    The muted " · read {date}" suffix is appended to whichever line
    ends up LAST in the rendered list (never hardcoded to one specific
    verdict) - RUBRIC_VERSION v5 requires this now that any of the four
    lines, not just one_foot_hurdle, can legitimately be the last one
    actually present (e.g. a row with market_structure and munger_
    quality but no big_wave/one_foot_hurdle).

    Every value is read as the already-validated lower-case string
    top100_engine._parse_response_json() stored (anything outside each
    field's own small fixed vocabulary was already forced to None
    there) - this function never re-validates, it only maps a
    known-good value to its chip style."""
    if not score_row or score_row.get("not_rated"):
        return ""
    structure = score_row.get("market_structure")
    munger = score_row.get("munger_quality")
    wave = score_row.get("big_wave")
    hurdle = score_row.get("one_foot_hurdle")
    if not structure and not munger and not wave and not hurdle:
        return ""

    lines = []
    if structure:
        bg, border, color = _STRUCTURE_CHIP_STYLE.get(structure, _STRUCTURE_CHIP_STYLE["competitive"])
        chip = _shelf_chip_html(_t(f"structure_{structure}", lang), bg, border, color)
        label = html.escape(_t("market_structure_label", lang))
        comment = _normalize_comment_period(score_row.get("market_structure_comment"))
        lines.append(f"{chip} <b style='color:#e6edf5;'>{label}:</b> {comment}")

    if munger:
        if munger == "yes":
            chip = _shelf_chip_html(_t("munger_yes_chip", lang), *_MUNGER_YES_STYLE)
        else:
            chip = _shelf_chip_html(_t("munger_no_chip", lang), *_MUNGER_NO_STYLE)
        label = html.escape(_t("business_quality_label", lang))
        comment = _normalize_comment_period(score_row.get("munger_comment"))
        lines.append(f"{chip} <b style='color:#e6edf5;'>{label}:</b> {comment}")

    if wave:
        if wave == "tailwind":
            chip = _shelf_chip_html(_t("big_wave_tailwind_chip", lang), *_BIG_WAVE_TAILWIND_STYLE)
        elif wave == "headwind":
            chip = _shelf_chip_html(_t("big_wave_headwind_chip", lang), *_SHELF_CHIP_NOT_RATED)
        else:
            chip = _shelf_chip_html(_t("big_wave_flat_chip", lang), *_BIG_WAVE_FLAT_STYLE)
        label = html.escape(_t("big_wave_label", lang))
        comment = _normalize_comment_period(score_row.get("big_wave_comment"))
        lines.append(f"{chip} <b style='color:#e6edf5;'>{label}:</b> {comment}")

    if hurdle:
        if hurdle == "yes":
            chip = _shelf_chip_html(_t("one_foot_yes_chip", lang), *_ONE_FOOT_YES_STYLE)
        else:
            chip = _shelf_chip_html(_t("one_foot_no_chip", lang), *_SHELF_CHIP_NOT_RATED)
        label = html.escape(_t("easy_decision_label", lang))
        comment = _normalize_comment_period(score_row.get("one_foot_comment"))
        lines.append(f"{chip} <b style='color:#e6edf5;'>{label}:</b> {comment}")

    # The date suffix belongs on whichever line rendered LAST, whatever
    # verdict that happens to be - never hardcoded to one specific line.
    lines[-1] = lines[-1] + _scored_date_suffix_html(score_row, lang)

    return (
        "<div style='color:#9fb8d4;background:#0d1b2e;border:1px solid #1e3a5f;"
        "border-radius:9px;padding:8px 12px;margin-top:7px;font-size:12px;line-height:1.55;'>"
        + "<br>".join(lines) +
        "</div>"
    )


def _row_edge_accent_style(score_row):
    """The mock's own "red row-edge accent" for a severity 4-5
    inversion (XRO/OCL rows) - a coloured left border on the row card
    itself, so the alert is visible without opening anything."""
    if not score_row or score_row.get("not_rated"):
        return ""
    severity = score_row.get("inversion_severity")
    if severity is not None and severity >= _SEVERITY_ALERT_MIN:
        return f"border-left:4px solid {compounder_ui._CP_COLOR_TEXT['red']};"
    return ""


def _render_row(rank, row, lang, finer_industry, sort_mode, origin_badge_html=None,
                 country_badge_html=None, home_country_html=None, recent_badge_html=None,
                 cross_list_chip_html=None, near_cutoff_gap_html=None):
    """One RATED company row - rank/ticker(linked), the leading number
    for the active sort (task's own "the leading number on each row is
    the one doing the sorting"), the other stats next to it, the ten
    dimension chips (each with a hover tooltip), free sentiment/
    tradability chips, the inversion line (severity-styled), and a
    row-level details toggle that expands every one of the ten
    justifications stacked - the SAME text the hover tooltips carry,
    so a phone (no hover) or a "read everything" desktop visit never
    leaves a justification unreachable.

    PRECONDITION (Top 100 Ranking Rework): only ever called for a
    RATED row - composite is not None, score_row is not None and not
    not_rated. Both callers (_render_top20_tab, _render_full100_tab)
    already filter to that via _sort_and_gate_rated() before reaching
    here; an unrated company lives in the bottom shelf instead
    (_shelf_row_html), which has no dimension chips or Research Score
    to show. score_row may be a previous-rubric FALLBACK score (see
    _score_row_with_fallback()'s own docstring, RUBRIC_VERSION v4) -
    rendered identically either way except for the small "previous
    rubric" chip row["is_fallback_score"] adds near the metrics
    cluster below.

    `finer_industry` (Top 100 Commit 5, 25 Sep 2026, owner-reported,
    industry mock): this ticker's compounder_data.json industry string
    (or None), looked up ONCE per page render by the caller (_finer_
    industry_by_ticker()) rather than re-reading that file per row -
    combined with row["sector"] into the industry tag right after the
    company name, present on normal and red-alert rows alike.

    `origin_badge_html` (Top 20 Australia guaranteed-twenty, 25 Sep
    2026, owner-approved mock): the teal "TOP 200 · #<n>" / violet
    "ASX EXTENSION" badge HTML (or None - every other tab passes
    nothing, unaffected) - Top 20 Australia's own caller (_render_
    top20_australia_tab()) computes this fresh per row, right after
    the industry tag, matching the mock's own DOM order.

    `country_badge_html` (Director's TASK 7, 14 Oct 2026): the small
    country-name chip the "Top 20 · Europe" tab alone passes (rule 2a,
    "each Europe card shows its country") - None everywhere else,
    unaffected. Mutually exclusive with `origin_badge_html` in
    practice (only Australia passes one, only Europe the other), so
    there's no ordering rule between them beyond both landing right
    after the "also trades as" chip, same slot origin_badge_html
    already used alone.

    `home_country_html` (TASK 24, Director-directed, 29 Oct 2026, the
    new "Top 20 · Foreign US-listed" tab): None everywhere else,
    unaffected. When set, rendered as its own line right under the
    header row (ticker/company name/badges/metrics), before the
    dimension chips - same small plain-text style as the Scanner
    page's own "Home Country" label (see _home_country_label_html()'s
    own docstring), never the bordered chip style `country_badge_html`
    uses.

    `recent_badge_html` (TASK 30, Director-directed, 4 Nov 2026, Part
    A): the blue "Recently added · <date>" pill (or None - every
    caller passes recent_badge_map.get(ticker), which is None/missing
    for a ticker whose streak didn't qualify, or for every ticker at
    all while the TOP200_RECENT_BADGE_LIVE gate is closed to this
    viewer) - lands in the SAME badge slot origin_badge_html/country_
    badge_html already use, right after them, so it can appear
    alongside either (a newly-added Australian row can carry BOTH its
    origin badge and this one).

    `cross_list_chip_html` (TASK 44 item 10, Director-directed, 11 Nov
    2026): the pre-built "★ Also on Quality on sale · #<n>" / "★ Also
    in Top 200 · #<n>" pill (or None - every caller that doesn't pass
    one is unaffected), rendered on row 3 right after the drop chip -
    see _cross_list_chip_html()'s own docstring.

    `near_cutoff_gap_html` (TASK 48 part B, Director-directed, 12 Nov
    2026): the pre-built "-X.X below cut-off" pill (or None - every
    other caller is unaffected), rendered on row 3 right after the
    cross-list chip - see _near_cutoff_gap_chip_html()'s own
    docstring. Only the "Near the cut-off" tab itself ever passes
    one."""
    ticker = row["ticker"]
    score_row = row["score_row"]

    header_bits = [
        f"<span style='color:#5b7290;font-family:ui-monospace,Menlo,SFMono-Regular,monospace;"
        f"font-size:12px;'>#{rank}</span>",
        f"<a href='/deep-dive?ticker={html.escape(ticker)}' target='_self' "
        "style='color:#5ed3f0;font-weight:700;text-decoration:none;font-size:14px;'>"
        f"{html.escape(ticker)}</a>",
    ]
    if row.get("company_name"):
        header_bits.append(f"<span style='color:#8aa0b8;font-size:12px;'>{html.escape(row['company_name'])}</span>")
    industry_tag = _industry_tag_html(row.get("sector"), finer_industry)
    if industry_tag:
        header_bits.append(industry_tag)
    # Top 100 Commit 3 (27 Sep 2026, owner-reported): the share-class
    # dedupe (top100_engine._dedupe_share_classes()) keeps only ONE
    # ticker of a pair like GOOG/GOOGL - this surfaces the other one it
    # collapsed so a reader who searches the dropped ticker still finds
    # the company, without a second, fully-duplicate row ever existing.
    if row.get("also_trades_as"):
        header_bits.append(
            "<span style='display:inline-block;background:#0e1930;border:1px solid #2a3f63;"
            "color:#7f95b3;border-radius:6px;padding:1px 9px;font-size:10.5px;'>"
            f"{html.escape(_t('also_trades_as_chip', lang, ticker=row['also_trades_as']))}</span>"
        )
    if origin_badge_html:
        header_bits.append(origin_badge_html)
    if country_badge_html:
        header_bits.append(country_badge_html)
    if recent_badge_html:
        header_bits.append(recent_badge_html)
    header_bits.append(_leading_metric_html(row, sort_mode, lang))
    secondary_html = _secondary_metrics_html(row, sort_mode, lang)
    if secondary_html:
        header_bits.append(secondary_html)
    # Previous-rubric fallback (26 Sep 2026, owner-reported gap,
    # RUBRIC_VERSION v4) - see _score_row_with_fallback()'s own
    # docstring for what this means. Placed right next to the metrics
    # cluster the Research Score itself sits in (leading or secondary,
    # depending on sort_mode) - same muted visual family as the
    # AWAITING shelf chip, so a reader immediately recognises "this
    # analysis predates the current rubric" without a legend.
    if row.get("is_fallback_score"):
        header_bits.append(_shelf_chip_html(_t("previous_rubric_chip", lang), *_SHELF_CHIP_AWAITING))
    stale_chip = _stale_valuation_chip_html(row, lang)
    if stale_chip:
        header_bits.append(stale_chip)
    dcf_unreliable_chip = _dcf_unreliable_chip_html(row, lang)
    if dcf_unreliable_chip:
        header_bits.append(dcf_unreliable_chip)
    quality_exception_chip = _quality_exception_chip_html(row, lang)
    if quality_exception_chip:
        header_bits.append(quality_exception_chip)

    spread_pct = _tradability_spread_pct(ticker)
    tradable_chip = ""
    if spread_pct is not None and spread_pct > TRADABILITY_SPREAD_THRESHOLD_PCT:
        tradable_chip = _tradability_chip_html(spread_pct, lang)
    sentiment_chip = _sentiment_chip_html(row.get("psychology"), lang)

    # TASK 40 (Director-directed, 8 Nov 2026, card-layout review): the
    # support chip (TASK 36) is its OWN row, in its OWN div, never
    # folded into header_bits/tradable_chip/sentiment_chip's shared
    # wrapping flex container above - that container's own content/
    # order is otherwise byte-identical to before TASK 36 ever
    # touched this function, so rows 1-2 can never move or re-wrap
    # because of this chip's presence or width. TASK 39's drop-from-
    # 3y-peak chip lands in this SAME row, as its own sibling pill
    # (never textually merged with the support chip's own string).
    support_chip = _support_chip_html(row, lang)
    drop_chip = _drop_chip_html(row, lang)
    cross_list_chip_html = cross_list_chip_html or ""
    near_cutoff_gap_html = near_cutoff_gap_html or ""
    support_row_html = (
        "<div style='display:flex;flex-wrap:wrap;align-items:center;gap:12px;margin-top:6px;'>"
        + support_chip + drop_chip + cross_list_chip_html + near_cutoff_gap_html + "</div>"
    ) if (support_chip or drop_chip or cross_list_chip_html or near_cutoff_gap_html) else ""
    # TASK 39's own mini chart - a separate row below the chip row (not
    # inside the chip row's flex container, which is sized for pills,
    # not an SVG), gated the same way, "" (no row at all) when there's
    # nothing to draw.
    drop_chart_html = _drop_chart_svg_html(row, lang)

    st.markdown(
        f"<div style='background:#0b1526;border:1px solid #1a2b4a;{_row_edge_accent_style(score_row)}"
        "border-radius:10px;padding:10px 14px;margin-bottom:8px;'>"
        "<div style='display:flex;flex-wrap:wrap;align-items:center;gap:12px;'>"
        + "".join(header_bits) + tradable_chip + sentiment_chip +
        "</div>"
        + support_row_html
        + drop_chart_html
        + (home_country_html or "") +
        "<div style='margin-top:8px;'>"
        + "".join(
            _score_chip_html(key, (score_row["dims"].get(key) or {}).get("score"),
                              score_row["dims"].get(key), lang)
            for key in top100_engine.DIMENSION_KEYS
        )
        + "</div>"
        + card_extras_render.card_extras_chip_row_html(ticker, lang)
        + _inversion_line_html(score_row, lang)
        + _competitive_landscape_html(score_row, lang)
        + _headwind_line_html(score_row, lang)
        + temp_setback_render.card_box_html(ticker, lang)
        + estimate_revision_render.forecast_line_html(ticker, lang) +
        "</div>",
        unsafe_allow_html=True,
    )

    # Row-level details toggle (task's own words) - the tap-expand path
    # for phones (no hover) AND the desktop "read everything" path.
    with st.expander(f"{ticker} — {_t('why_here_label', lang)}", expanded=False):
        st.markdown(
            f"**{html.escape(_t('dividend_yield_label', lang))}:** "
            + _dividend_yield_html(row.get("dividend_yield_pct"), lang),
            unsafe_allow_html=True,
        )
        for key in top100_engine.DIMENSION_KEYS:
            dim = score_row["dims"].get(key) or {}
            if dim.get("score") is None and not dim.get("justification"):
                continue
            score_text = str(dim["score"]) if dim.get("score") is not None else "—"
            period = f" ({dim['source_period']})" if dim.get("source_period") else ""
            st.markdown(
                f"**{html.escape(_t(f'dim_{key}', lang))} — {html.escape(score_text)}**"
                f"{html.escape(period)}  \n{html.escape(dim.get('justification') or '')}"
            )


def _score_row_with_fallback(ticker, scores):
    """Previous-rubric fallback (26 Sep 2026, owner-reported gap,
    RUBRIC_VERSION v4) - score_row for one ticker: the current-rubric
    score if it exists (from the pre-fetched `scores` map), else the
    most recent score from a PREVIOUS rubric version (top100_store.
    latest_score_previous_rubric()). Returns (score_row,
    is_fallback_score) - is_fallback_score is True only when a fallback
    score was actually used to fill score_row; it is never True when
    score_row is None (no score exists under ANY rubric yet - a
    genuinely new pool entrant, or the ticker really has never been
    scored - today's existing AWAITING/NOT RATED shelf behaviour is
    completely unchanged for that case). Fixes the known gap re-opened
    by every RUBRIC_VERSION bump: without this, every pooled company
    reads as unscored the moment the version string changes, and the
    page goes blank/AWAITING until the next nightly run finishes
    re-scoring (which can take up to a day) - this was already a known,
    documented gap at the v2->v3 bump, closed here so it can't recur
    at v4 or any future bump. Shared by _enriched_pool()/
    _enriched_asx_extension() so both tabs apply the exact same rule.

    Results-driven Top 100 refresh (27 Sep 2026): this used to take a
    `quarter` argument and prefer an exact same-quarter/model match
    before falling back to the latest row under any other rubric - see
    top100_store.latest_score_previous_rubric()'s own docstring for why
    that branch was dropped (a calendar quarter is no longer a
    meaningful axis to match on). Behaviour for every existing caller is
    unchanged - the store function's own "latest row under any other
    rubric" is what this always effectively fell through to anyway once
    a company had been scored more than once under a retired rubric."""
    score_row = scores.get(ticker)
    if score_row is not None:
        return score_row, False
    fallback = top100_store.latest_score_previous_rubric(
        ticker, top100_engine.MODEL_TOP100, top100_engine.RUBRIC_VERSION)
    return fallback, fallback is not None


def _enrich_rows(rows, scores, failures, presence_map=None):
    """Shared enrichment loop for _enriched_pool()/_enriched_asx_
    extension() - "score_row"/"composite"/"is_fallback_score" exactly
    as before, plus "score_failure" (audit fixes, Commit 1, 30 Sep
    2026): the row's own top100_store.score_failures_for_model() entry
    (or None), read once per page render and passed in rather than
    queried per ticker - _shelf_row_html() uses it to show a distinct
    "scoring failed" caption once a ticker has hit top100_engine.
    TOP100_FAILURE_MAX_ATTEMPTS strikes under the CURRENT rubric,
    instead of the generic "scored automatically at the next nightly
    run" AWAITING caption, which would otherwise be actively
    misleading for a ticker this rubric has given up retrying.

    "presence_nights" (TASK 80, Director-directed, owner-approved, 27
    Nov 2026): the row's own top100_store.pool_presence_map() entry (0
    if `presence_map` is None or the ticker is absent from it - same
    "never seen yet" convention top100_engine._true_newcomer_gated()
    already uses) - _shelf_row_html() uses it to tell apart a genuine
    newcomer still in its 5-night probation from an older pool member
    that's simply still waiting on tonight's scoring run (or was
    blocked by an AI auth failure) - see that function's own docstring."""
    out = []
    presence_map = presence_map or {}
    for row in rows:
        score_row, is_fallback = _score_row_with_fallback(row["ticker"], scores)
        composite = top100_engine.composite_score(score_row)
        out.append({
            **row,
            # TASK 13 (18 Oct 2026, Director-directed, URGENT): recomputed
            # here rather than trusted from the stored pool row, so the
            # page is right immediately - before the next 23:00 UTC
            # selection rewrites the pool with top100_engine.py's own
            # TASK 13 fix. Every row this function returns flows through
            # _enriched_pool()/_enriched_asx_extension() into every tab
            # (the Top 20 country filters, the USD-count caption, the
            # Full 100 tab) and the admin dry-run helper below, so fixing
            # it once here fixes all of them - no separate per-call-site
            # patch needed.
            "currency": fcf_valuation_engine.trading_currency_for(row["ticker"]),
            "score_row": score_row, "composite": composite,
            "is_fallback_score": is_fallback,
            "score_failure": failures.get(row["ticker"]),
            "presence_nights": presence_map.get(row["ticker"], 0)})
    return out


def _enriched_pool():
    """current_pool() rows, each augmented with "score_row" (this
    ticker's latest current-rubric score - top100_store.latest_scores_
    for_model() - or a previous-rubric fallback, see _score_row_with_
    fallback()'s own docstring - or None if neither exists), "composite"
    (top100_engine.composite_score(), or None), "is_fallback_score"
    (True only when score_row came from the fallback), "score_
    failure" and "presence_nights" (see _enrich_rows()'s own
    docstring) - the one place every tab reads from, so the Top 20
    tabs and the Full 100 tab can never compute composite differently
    from each other.

    Results-driven Top 100 refresh (27 Sep 2026): reads latest_scores_
    for_model() instead of scores_for_quarter_model(current_quarter(),
    ...) - a calendar quarter is no longer a meaningful read-path key
    (a ticker can now be re-scored mid-quarter on new results, or held
    past a quarter boundary on an unchanged results signal), so this
    always finds each ticker's single newest current-rubric row
    regardless of what string is in its own score key."""
    pool = top100_store.current_pool()
    scores = top100_store.latest_scores_for_model(
        top100_engine.MODEL_TOP100, top100_engine.RUBRIC_VERSION)
    failures = top100_store.score_failures_for_model(
        top100_engine.MODEL_TOP100, top100_engine.RUBRIC_VERSION)
    presence_map = top100_store.pool_presence_map([r["ticker"] for r in pool])
    return _enrich_rows(pool, scores, failures, presence_map)


def _enriched_asx_extension():
    """top100_store.current_asx_extension() rows, augmented with score_
    row/composite/is_fallback_score/score_failure/presence_nights
    exactly like _enriched_pool() does for the global pool - Top 20
    Australia's own guaranteed-twenty supplement. NEVER read by any
    other tab, the homepage teaser, or the changes strip - they all
    read _enriched_pool() (i.e. top100_store.current_pool()) alone,
    which never includes an extension row."""
    extension = top100_store.current_asx_extension()
    scores = top100_store.latest_scores_for_model(
        top100_engine.MODEL_TOP100, top100_engine.RUBRIC_VERSION)
    failures = top100_store.score_failures_for_model(
        top100_engine.MODEL_TOP100, top100_engine.RUBRIC_VERSION)
    presence_map = top100_store.pool_presence_map([r["ticker"] for r in extension])
    return _enrich_rows(extension, scores, failures, presence_map)


def _foreign_us_listed_home_country_by_ticker():
    """{ticker: home_country} for every row of the latest saved "Foreign
    US-listed" scan (TASK 24, Director-directed, 29 Oct 2026) whose own
    "Home Country" field is not "United States". allow_private=True on
    the scan_store read: this universe ships private by default (TASK
    22), and this classification needs to see its rows to even build
    the USA-only split/new tab - it is scan_store.is_private_universe()
    gating a DIFFERENT reader (the Scanner picker/deep link) that keeps
    the underlying universe non-public, not this one; the TOP20_
    FOREIGN_TAB_LIVE gate below is what keeps this page's OWN result
    owner-only until the owner flips it on.

    Classification is keyed off THIS universe's own saved rows, never a
    pool row's own "universe" field - top100_store's freshest-row-wins
    pool construction can file the same ticker under a completely
    different universe (e.g. "S&P 400") if that happens to be the most
    recent scan to touch it, so a pool row's current "universe" string
    alone is not a reliable "is this a foreign US-listed company"
    signal.

    Loaded ONCE per page render by the caller (render_top100_page()),
    not once per row - a single JSON file read, same "load once, look
    up per row" convention _finer_industry_by_ticker() already uses."""
    payload = scan_store.load_scan_raw("Foreign US-listed", allow_private=True)
    if not payload:
        return {}
    out = {}
    for row in payload.get("rows") or []:
        ticker = row.get("Ticker")
        home_country = row.get("Home Country")
        # TASK 26 (Director-directed, 1 Nov 2026, real crash): a row's
        # "Home Country" can be pandas NaN (a float) rather than a
        # missing/empty string once this scan's own rows have passed
        # through a pandas DataFrame somewhere upstream - NaN is
        # truthy, so a plain `if home_country` check (and, further
        # downstream, html.escape(home_country)) would crash exactly
        # like app.py's own Comparison page did. isinstance-checking
        # for a real, non-empty string is the only safe truthiness
        # test for a value that can come from a pandas row.
        if (ticker and isinstance(home_country, str) and home_country.strip()
                and home_country != "United States"):
            out[ticker] = home_country
    return out


def _home_country_label_html(home_country):
    """Same small, plain (non-chip) text style as the Scanner page's
    own "Home Country" label (app.py, TASK 22/22b) - deliberately NOT
    the bordered/background chip style _market_tab_country_badge_html()
    above uses for the Europe tab, which is a tab-wide grouping badge,
    not this per-company metadata line."""
    return (
        "<div style='font-size:11px;color:#8aa0b8;font-weight:400;'>"
        + html.escape(home_country) + "</div>"
    )


def _render_top20_tab(enriched, lang, finer_industry, sort_mode, currency=None, filters=None,
                       exclude_tickers=None, only_tickers=None, home_country_by_ticker=None,
                       recent_badge_map=None, quality_on_sale_rank_map=None):
    """Top 20 by the active sort (point 2, "applying to every tab
    including Full 100"). Point 3: unrated companies are excluded from
    the Top 20 tabs entirely - never shown here, not even in a shelf -
    which falls straight out of _sort_and_gate_rated() only ever
    returning rated rows.

    `filters` (Top 100 filter row, 1 Oct 2026): applied AFTER rank
    1..20 is assigned to this tab's own list, via _ranked_rows_after_
    filters() - a row the filter hides never shifts a later row's rank
    up, and this tab's "20" ceiling itself is untouched (the filter
    only ever hides rows already inside the top 20, never reaches
    further down the list to replace one).

    `exclude_tickers`/`only_tickers` (TASK 24, Director-directed, 29
    Oct 2026, both optional sets, mutually exclusive in practice - only
    the USA tab passes the former, only the new "Top 20 · Foreign US-
    listed" tab passes the latter): narrow `rows` by ticker right after
    the currency filter, same place in the pipeline. `None` (the
    default for both) skips that narrowing entirely - every other
    caller is unaffected. `home_country_by_ticker` (optional dict) is
    forwarded to _render_row() as a small label for any row whose
    ticker is a key in it; omitted or a miss, no label - every other
    caller is unaffected. `recent_badge_map` (TASK 30, Part A):
    {ticker: badge_html} - None/missing ticker renders no badge.

    `quality_on_sale_rank_map` (TASK 59, Director-directed, 14 Nov
    2026 - this tab, _render_top20_australia_tab() and _render_top20_
    market_tab() were the only three tabs _render_full100_tab()'s own
    TASK 44 item 10 cross-list chip never reached, since render_
    top100_page() built _qos_rank_map but only ever passed it to Full
    200/Near the cut-off): {ticker: 1-based rank in quality_on_sale_
    candidates()'s own ordered list} - same "None/empty renders no
    chip at all" default as _render_full100_tab()'s own param, see
    that function's own docstring for the full reasoning."""
    recent_badge_map = recent_badge_map or {}
    quality_on_sale_rank_map = quality_on_sale_rank_map or {}
    rows = _sort_and_gate_rated(enriched, sort_mode)
    if currency:
        rows = [r for r in rows if r["currency"] == currency]
    if exclude_tickers is not None:
        rows = [r for r in rows if r["ticker"] not in exclude_tickers]
    if only_tickers is not None:
        rows = [r for r in rows if r["ticker"] in only_tickers]
    rows = rows[:20]
    if not rows:
        st.caption(_t("empty_tab", lang))
        return
    ranked = _ranked_rows_after_filters(rows, filters)
    if not ranked:
        st.caption(_t("filter_no_matches", lang))
        return
    for i, row in ranked:
        home_country_html = None
        if home_country_by_ticker:
            _hc = home_country_by_ticker.get(row["ticker"])
            # TASK 26 (Director-directed, 1 Nov 2026, real crash):
            # belt-and-braces - _foreign_us_listed_home_country_by_
            # ticker() already excludes a non-string value, but this
            # is the actual render boundary (_home_country_label_html()
            # calls html.escape(), which raises on a float), so it
            # gets its own isinstance check too rather than trusting
            # the dict was built safely.
            if isinstance(_hc, str) and _hc.strip():
                home_country_html = _home_country_label_html(_hc)
        _qos_rank = quality_on_sale_rank_map.get(row["ticker"])
        _render_row(i, row, lang, finer_industry.get(row["ticker"]), sort_mode,
                    home_country_html=home_country_html,
                    recent_badge_html=recent_badge_map.get(row["ticker"]),
                    cross_list_chip_html=(
                        _cross_list_chip_html("quality_on_sale", _qos_rank, lang)
                        if _qos_rank is not None else None
                    ))


def _render_full100_tab(enriched, lang, finer_industry, sort_mode, filters=None, recent_badge_map=None,
                         quality_on_sale_rank_map=None):
    """Full 100: the rated companies under the active sort, then
    (point 3) a labelled bottom shelf of unrated companies ordered by
    Value Score among themselves - shown under every sort view except
    "Best value today" (the >=70 gate excludes an unrated company from
    that view exactly as it excludes any rated company that misses the
    cut, so a company with no Research Score at all has nothing to
    show there either).

    `filters` (Top 100 filter row, 1 Oct 2026): applied to the rated
    list only, preserving each surviving row's rank from the FULL
    (pre-filter) list - see _ranked_rows_after_filters(). The bottom
    shelf itself is never filtered (it carries no verdicts to filter
    on) and always renders in full, per the task's own rule.

    `recent_badge_map` (TASK 30, Part A): {ticker: badge_html} - None/
    missing ticker renders no badge, on either the rated rows or the
    bottom shelf.

    `quality_on_sale_rank_map` (TASK 44 item 10, Director-directed, 11
    Nov 2026): {ticker: 1-based rank in quality_on_sale_candidates()'s
    own ordered list} - None/empty (the default - every caller before
    this task, and this one too while TOP200_QUALITY_ON_SALE_LIVE is
    off for a non-owner viewer, since render_top100_page() only ever
    builds a non-empty map under that same gate) renders no cross-list
    chip at all, byte-identical to before this task. A ticker missing
    from the map (not a "Quality on sale" candidate today) gets no
    chip either - only a hit renders _cross_list_chip_html()."""
    recent_badge_map = recent_badge_map or {}
    quality_on_sale_rank_map = quality_on_sale_rank_map or {}
    rows = _sort_and_gate_rated(enriched, sort_mode)
    if not rows:
        st.caption(_t("empty_tab", lang))
    else:
        ranked = _ranked_rows_after_filters(rows, filters)
        if not ranked:
            st.caption(_t("filter_no_matches", lang))
        else:
            for i, row in ranked:
                _qos_rank = quality_on_sale_rank_map.get(row["ticker"])
                _render_row(i, row, lang, finer_industry.get(row["ticker"]), sort_mode,
                            recent_badge_html=recent_badge_map.get(row["ticker"]),
                            cross_list_chip_html=(
                                _cross_list_chip_html("quality_on_sale", _qos_rank, lang)
                                if _qos_rank is not None else None
                            ))

    if sort_mode != SORT_VALUE_TODAY:
        if top100_engine.is_backfill_live():
            # COMMIT 3: with the switch ON, `enriched` (current_pool())
            # can only ever contain RATED/WAITING rows (an UNRATED_
            # MODEL/UNRATED_FAILED candidate was set aside at selection
            # time, never saved into the ordinary pool) - so the old
            # mixed shelf would show WAITING rows ONLY, which must never
            # be shown publicly. Render the dedicated "Not rated"
            # section instead, from the separately-stored set-aside
            # rows - never the old shelf.
            _render_not_rated_section(top100_store.current_backfill_set_aside(), lang)
        else:
            shelf_rows = sorted(
                (r for r in enriched if r["composite"] is None),
                key=_key_value_score,
            )
            _render_bottom_shelf(shelf_rows, lang, recent_badge_map=recent_badge_map)


def _quality_on_sale_live():
    """TOP200_QUALITY_ON_SALE_LIVE gate (TASK 42 item 6b, Director-
    directed, 8 Nov 2026, test stage - owner approval before go-live):
    same shape as _drop_chip_live()/_support_chip_live() above -
    unset/"0" = owner-only (the admin preview still sees the tab),
    "1" = live for everyone. This task never sets it; the owner flips
    it on Railway by hand after reviewing the test report."""
    return os.environ.get("TOP200_QUALITY_ON_SALE_LIVE", "0").strip() == "1"


_QUALITY_ON_SALE_PAGE_SIZE = 20


def _quality_on_sale_candidate_rows(candidates):
    """TASK 44 item 1 (Director-directed, 11 Nov 2026): {ticker: row}
    for every "Quality on sale" candidate, enriched exactly like
    _enriched_pool()/_enriched_asx_extension() (score_row/composite/
    is_fallback_score/score_failure) - whether or not the candidate is
    a current Top 200 pool/extension member. Pool/extension candidates
    come straight from those two existing functions (no second lookup);
    a candidate OUTSIDE both (the widened-source case this task exists
    to fix) is enriched here via its own top100_engine._build_best_by_
    ticker() row, fed through the SAME _enrich_rows() helper - no
    second, parallel enrichment logic. Any lookup/enrichment failure
    for the non-pool group is logged and simply leaves those tickers
    out of the returned dict (the caller already treats a missing
    ticker as "skip, not rated" - never a crash)."""
    by_ticker = {r["ticker"]: r for r in (_enriched_pool() + _enriched_asx_extension())}
    missing_tickers = [c["ticker"] for c in candidates if c["ticker"] not in by_ticker]
    if missing_tickers:
        try:
            best_by_ticker, _ = top100_engine._build_best_by_ticker()
            extra_rows = [best_by_ticker[t] for t in missing_tickers if t in best_by_ticker]
            if extra_rows:
                scores = top100_store.latest_scores_for_model(
                    top100_engine.MODEL_TOP100, top100_engine.RUBRIC_VERSION)
                failures = top100_store.score_failures_for_model(
                    top100_engine.MODEL_TOP100, top100_engine.RUBRIC_VERSION)
                for r in _enrich_rows(extra_rows, scores, failures):
                    by_ticker[r["ticker"]] = r
        except Exception as e:
            print(f"[quality_on_sale] render: failed to enrich non-pool/extension "
                  f"candidates ({missing_tickers}): {e}")
    return by_ticker


def _render_quality_on_sale_tab(lang, finer_industry, sort_mode, recent_badge_map=None,
                                 top_200_rank_map=None, candidates_result=None):
    """TASK 42 item 6b + TASK 44 (Director-directed): top100_engine.
    quality_on_sale_candidates()'s own list (Quality/drop/clean-data
    already filtered, already ranked by Research Score - TASK 44 item
    9, scored candidates first, unscored after - already capped at
    QUALITY_ON_SALE_MAX_CANDIDATES) rendered with the SAME _render_row()
    every other tab uses - full dimension chips, the TASK 36/39 support
    + drop chips included for free via that function's own existing
    wiring, no separate card template for this tab.

    TASK 44 item 1: candidates can now be OUTSIDE the current Top 200
    pool + ASX extension entirely (the widened, full-universe source -
    see quality_on_sale_candidates()'s own docstring). For any
    candidate NOT already covered by _enriched_pool()/_enriched_asx_
    extension(), this function enriches it itself - a SEPARATE
    top100_engine._build_best_by_ticker() call (same cost class as the
    one quality_on_sale_candidates() already made; this tab is owner/
    test-stage traffic only, never a page every visitor hits) feeding
    the SAME _enrich_rows() helper _enriched_pool() itself uses, so a
    non-pool candidate's card is built from the exact same score_row/
    composite/is_fallback_score logic, never a second, parallel one.

    TASK 44 item 9: only the first _QUALITY_ON_SALE_PAGE_SIZE (20)
    candidates render initially; a "Show all (N)" button (session-
    state toggle, same pattern as every other show-more control on
    this site) reveals the rest on click - never re-fetches or re-
    ranks, purely a display-layer slice of the SAME already-computed,
    already-ordered list.

    This tab's OWN rank numbering follows the already-decided Research-
    Score/unscored order (top100_engine's own sort), never `sort_mode`
    - `sort_mode` is passed through only so _render_row()'s leading-
    metric display matches the rest of the page (the same page-level
    sort control every other tab shows its leading number under), per
    the existing convention every tab function already follows.

    A candidate ticker whose enriched row has no RATED score_row (e.g.
    a qualifier Claude hasn't yet scored with the 10-dimension rubric)
    is skipped with a log line, never rendered half-built - _render_
    row()'s own precondition is a rated row only, and this tab has no
    shelf of its own to put an unrated candidate in (TASK 44 item 2's
    own scoring-ingest integration - see top100_engine._select_
    quality_on_sale_entrants()'s own docstring - is what's meant to
    shrink this skip list over time, not this render function).

    `top_200_rank_map` (TASK 44 item 10, Director-directed, 11 Nov
    2026): {ticker: 1-based global Value Score rank among the current
    Top 200 POOL} - the SAME map/number _origin_pool_badge_html()'s
    teal "TOP 200 · #<n>" badge uses, from _global_value_score_ranks().
    None/empty (the default) renders no "Also in Top 200" chip -
    render_top100_page() only ever builds a non-empty map under the
    same TOP200_QUALITY_ON_SALE_LIVE/owner gate this whole tab is
    already behind.

    `candidates_result` (TASK 44 item 10): the already-computed
    top100_engine.quality_on_sale_candidates() return value, passed
    down by render_top100_page() so it isn't computed twice per page
    render (once for this tab, once for the Full 200 tab's own cross-
    list rank map) - None (every existing caller, incl. every test)
    computes it itself exactly as before this task."""
    recent_badge_map = recent_badge_map or {}
    top_200_rank_map = top_200_rank_map or {}
    result = candidates_result if candidates_result is not None else top100_engine.quality_on_sale_candidates()
    candidates = result.get("candidates") or []
    if not candidates:
        st.caption(_t("empty_tab", lang))
        return

    by_ticker = _quality_on_sale_candidate_rows(candidates)

    _show_all_key = "quality_on_sale_show_all"
    _show_all = bool(st.session_state.get(_show_all_key, False))
    _visible_candidates = candidates if _show_all else candidates[:_QUALITY_ON_SALE_PAGE_SIZE]

    rank = 0
    for cand in _visible_candidates:
        row = by_ticker.get(cand["ticker"])
        if not row or not row.get("score_row") or (row["score_row"] or {}).get("not_rated"):
            print(f"[quality_on_sale] {cand['ticker']}: skipped - no rated score_row to render")
            continue
        rank += 1
        _top200_rank = top_200_rank_map.get(cand["ticker"])
        _render_row(rank, row, lang, finer_industry.get(row["ticker"]), sort_mode,
                    recent_badge_html=recent_badge_map.get(row["ticker"]),
                    cross_list_chip_html=(
                        _cross_list_chip_html("top_200", _top200_rank, lang)
                        if _top200_rank is not None else None
                    ))

    if not _show_all and len(candidates) > _QUALITY_ON_SALE_PAGE_SIZE:
        if st.button(_t("quality_on_sale_show_all_button", lang, count=len(candidates)),
                     key=f"{_show_all_key}_btn"):
            st.session_state[_show_all_key] = True
            st.rerun()


def _near_cutoff_candidate_rows(candidates):
    """TASK 48 part B (Director-directed, 12 Nov 2026): {ticker: row}
    for every "Near the cut-off" candidate, enriched exactly like
    _enriched_pool()/_quality_on_sale_candidate_rows()'s own non-pool
    branch. Every candidate here is, BY CONSTRUCTION, never a current
    Top 200 pool/extension member (top100_engine.near_cutoff_
    candidates() explicitly excludes incumbents) - so there's no
    "check _enriched_pool() first" step the way quality_on_sale's own
    helper needs; every candidate always gets its own top100_engine.
    _build_best_by_ticker() lookup, fed through the SAME _enrich_rows()
    helper every other tab's enrichment uses. A lookup/enrichment
    failure is logged and simply leaves that ticker out of the
    returned dict - the caller already treats a missing ticker as
    "skip, not rated", never a crash."""
    by_ticker = {}
    if not candidates:
        return by_ticker
    try:
        best_by_ticker, _ = top100_engine._build_best_by_ticker()
        rows = [best_by_ticker[c["ticker"]] for c in candidates if c["ticker"] in best_by_ticker]
        if rows:
            scores = top100_store.latest_scores_for_model(
                top100_engine.MODEL_TOP100, top100_engine.RUBRIC_VERSION)
            failures = top100_store.score_failures_for_model(
                top100_engine.MODEL_TOP100, top100_engine.RUBRIC_VERSION)
            for r in _enrich_rows(rows, scores, failures):
                by_ticker[r["ticker"]] = r
    except Exception as e:
        print(f"[near_cutoff] render: failed to enrich candidates: {e}")
    return by_ticker


def _render_near_cutoff_tab(lang, finer_industry, sort_mode, recent_badge_map=None,
                             quality_on_sale_rank_map=None, candidates_result=None):
    """TASK 48 part B (Director-directed, 12 Nov 2026): top100_engine.
    near_cutoff_candidates()'s own list (non-members within NEAR_
    CUTOFF_POINTS of the real cut-off, already ranked by Value Score
    descending, already capped at NEAR_CUTOFF_MAX_CANDIDATES) rendered
    with the SAME _render_row() every other tab uses - full dimension
    chips, support/drop chips included for free via that function's
    own existing wiring, no separate card template for this tab.
    Display only: these candidates never enter the real Top 200/ASX
    extension and never push anyone out - this tab exists purely so a
    reader can see who's hovering just below the line.

    Each card shows its own gap to the cut-off (_near_cutoff_gap_
    chip_html()) and, when the ticker is ALSO a "Quality on sale"
    candidate, the same cyan cross-list chip the Full 200 tab already
    uses - `quality_on_sale_rank_map` is render_top100_page()'s own
    already-computed map (TASK 44 item 10), passed down so it's never
    computed twice.

    `candidates_result` (same convention as the "Quality on sale" tab
    itself): the already-computed top100_engine.near_cutoff_
    candidates() return value - None (every existing caller, incl.
    every test) computes it itself.

    A candidate ticker whose enriched row has no RATED score_row (not
    yet scored, or a lookup failure) is skipped with a log line, never
    rendered half-built - same convention as every sibling tab. Empty
    candidate list renders the Director's own exact empty-state
    message ("No companies within 2 points of the cut-off today.")."""
    recent_badge_map = recent_badge_map or {}
    quality_on_sale_rank_map = quality_on_sale_rank_map or {}
    result = candidates_result if candidates_result is not None else top100_engine.near_cutoff_candidates()
    candidates = result.get("candidates") or []
    if not candidates:
        st.caption(_t("near_cutoff_empty", lang))
        return

    by_ticker = _near_cutoff_candidate_rows(candidates)

    rank = 0
    for cand in candidates:
        row = by_ticker.get(cand["ticker"])
        if not row or not row.get("score_row") or (row["score_row"] or {}).get("not_rated"):
            # TASK 83 item 4 (Director-directed, 28 Nov 2026, CIG case -
            # CONFIRMED BUG): this used to just skip + log, so an
            # unrated candidate within NEAR_CUTOFF_POINTS of the real
            # cut-off (never scored at all, or NOT RATED) was invisible
            # on this tab even though it's genuinely close - exactly
            # CIG's own shape. Rendered as a compact one-line row
            # instead (ticker, Value Score, the same gap chip the full
            # card uses, "not yet rated") - never the full _render_row()
            # card, since there are no dimension scores to show. Rated
            # cards (the branch below) are completely unchanged.
            st.markdown(_near_cutoff_compact_row_html(cand, lang), unsafe_allow_html=True)
            continue
        rank += 1
        _qos_rank = quality_on_sale_rank_map.get(cand["ticker"])
        _render_row(rank, row, lang, finer_industry.get(row["ticker"]), sort_mode,
                    recent_badge_html=recent_badge_map.get(row["ticker"]),
                    cross_list_chip_html=(
                        _cross_list_chip_html("quality_on_sale", _qos_rank, lang)
                        if _qos_rank is not None else None
                    ),
                    near_cutoff_gap_html=_near_cutoff_gap_chip_html(cand["gap_to_cutoff"], lang))


_RISK_REWARD_REASON_I18N_KEYS = {
    "missing_data": "risk_reward_reason_missing_data",
    "dcf_unreliable": "risk_reward_reason_dcf_unreliable",
    "not_scored": "risk_reward_reason_not_scored",
    "not_rated": "risk_reward_reason_not_rated",
}


def _risk_reward_excluded_reason_text(reason_kind, lang):
    key = _RISK_REWARD_REASON_I18N_KEYS.get(reason_kind)
    return _t(key, lang) if key else (reason_kind or "")


def _risk_reward_membership_text(ticker, holdings_set, watchlist_set, lang):
    """TASK 86 item 4 - "holding"/"watchlist" tag text for one ticker,
    or "" when it's neither. Both can be true at once (a ticker can be
    held AND watchlisted) - joined with a slash, same convention as
    the task's own "holding"/"watchlist" wording."""
    tags = []
    if ticker in holdings_set:
        tags.append(_t("risk_reward_tag_holding", lang))
    if ticker in watchlist_set:
        tags.append(_t("risk_reward_tag_watchlist", lang))
    return " / ".join(tags)


def _risk_reward_hover_text(point, lang):
    """TASK 88 (Director-directed, owner feedback on a screen
    recording, 2 Dec 2026) - "the hover box is too big and covers
    other dots": trimmed to exactly 7 lines, in this fixed order -
    ticker (bold), company name, Business Risk, % upside to intrinsic
    value (the real, uncapped number even when the marker itself is
    drawn at the cap, plus the existing "capped" suffix when it
    applies), Price, Intrinsic Value, Research Score. Company name
    and Research Score are the only two lines ever omitted (when
    absent on this point), so the hover can be 5-7 lines, never more.

    TASK 86 added three more lines here - the 7 risk-input ratings,
    "Headwind: ...", and a holding/watchlist tag - all REMOVED by this
    task: the risk inputs were never asked for in the task's own hover
    spec, Headwind has no listed line either, and the tag already
    shows in the ranked table (TASK 86/87) and the diamond marker
    (TASK 86 item 4), so repeating it here only added bulk to the
    exact box the owner asked to shrink."""
    lines = [f"<b>{html.escape(point['ticker'])}</b>"]
    if point.get("company_name"):
        lines.append(html.escape(point["company_name"]))
    lines.append(f"{html.escape(_t('risk_reward_x_axis', lang))}: {point['risk']:.1f}")
    _upside_line = f"{html.escape(_t('risk_reward_y_axis', lang))}: {point['upside_pct']:.1f}%"
    if point.get("capped"):
        _upside_line += " " + html.escape(
            _t("risk_reward_capped_suffix", lang, pct=f"{point['upside_pct']:.0f}"))
    lines.append(_upside_line)
    _currency = (point.get("currency") or "").strip()
    _cur_prefix = f"{html.escape(_currency)} " if _currency else ""
    lines.append(f"{html.escape(_t('col_price', lang))}: {_cur_prefix}{point['price']:.2f}")
    lines.append(f"{html.escape(_t('col_intrinsic_value', lang))}: {_cur_prefix}{point['intrinsic_value']:.2f}")
    if point.get("composite") is not None:
        lines.append(f"{html.escape(_t('col_research_score', lang))}: {point['composite']:.1f}")
    return "<br>".join(lines)


def _risk_reward_market_group(ticker):
    """TASK 86 item 6 - the SAME market grouping the Top 20 by market
    tabs already use (_new_market_tab_plan() above): peer_context.
    market_for()'s own country, with continental Europe collapsed into
    one "Europe" bucket - USA/Australia keep their own names, matching
    their own dedicated tabs. The market filter multiselect groups by
    this, never a raw, ungrouped country list."""
    market = peer_context.market_for(ticker)
    return "Europe" if market in _EUROPE_COUNTRIES else market


def _risk_reward_jitter(ticker):
    """TASK 86 item 3 - deterministic +/-1.5 x-axis jitter, seeded by
    the ticker's own text (hashlib.md5 - NEVER Python's built-in
    hash(), which is salted per-process via PYTHONHASHSEED and would
    move every dot on every rerun). Chart-position-only: hover and the
    ranked table always show the real, un-jittered "risk" field -
    this exists purely so two companies that land on the exact same
    risk reading don't draw as one indistinguishable dot."""
    digest = hashlib.md5(ticker.encode("utf-8")).hexdigest()
    frac = (int(digest[:8], 16) % 10_000) / 10_000.0
    return (frac * 2.0 - 1.0) * 1.5


def _risk_reward_membership(email):
    """TASK 86 item 4 - (holdings_set, watchlist_set) for a logged-in
    user: every ticker in ANY of their portfolios (portfolio_store.
    get_holdings_all()) or on their watchlist (watchlist_store.
    get_watchlist()). Deferred imports, same reasoning as _is_owner_
    for_refresh()'s own docstring (this module has no top-level
    dependency on either store). (set(), set()) for no email - the
    caller only reaches this at all for a signed-in viewer, but this
    stays safe standalone too."""
    if not email:
        return set(), set()
    import portfolio_store
    import watchlist_store
    holdings = {h["ticker"] for h in portfolio_store.get_holdings_all(email) if h.get("ticker")}
    watchlist = set(watchlist_store.get_watchlist(email) or [])
    return holdings, watchlist


def _risk_reward_current_user_email():
    """Deferred, fail-closed email lookup - same shape as _is_owner_
    for_refresh() just above it in this module (an exception here -
    import failure, no signed-in session - resolves to "logged out",
    never the other way around)."""
    try:
        import paywall_engine
        return paywall_engine.current_user_email()
    except Exception:
        return None


def _risk_reward_hex_to_rgba(hex_color, alpha):
    """TASK 88 - "#rrggbb" -> "rgba(r,g,b,alpha)", so a trace's own
    hoverlabel background/border can be a semi-transparent version of
    that SAME trace's own marker colour (never one fixed, unrelated
    colour for every group)."""
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha})"


def _risk_reward_figure(plotted, floor, slope, lang, holdings_set=None, watchlist_set=None,
                         highlight=False, labeled_tickers=None):
    """Plotly scatter - x = Business Risk (0-100, TASK 86 item 3:
    jittered +/-1.5 per point, deterministic per ticker, so two
    companies with the exact same risk reading don't draw as one dot -
    hover/the ranked table always show the real, un-jittered number),
    y = % upside to intrinsic value (capped for display at top100_
    engine.RISK_REWARD_UPSIDE_CAP_PCT), a dashed diagonal hurdle line
    (required upside = floor + slope x risk - TASK 86 added the flat
    `floor`). Shape AND colour both carry the above/below split (never
    colour alone): green circle on/above the line, red triangle below.

    TASK 86 item 4: when `highlight` is True, any point whose ticker
    is in `holdings_set`/`watchlist_set` gets its own third group - a
    purple diamond - INSTEAD of the ordinary above/below shape, so a
    holding stands out as itself first; with `highlight` False (every
    pre-TASK-86 call, and the default for a logged-out viewer) every
    point still follows the plain above/below rule, byte-identical to
    TASK 85.

    TASK 86 item 7: `labeled_tickers` (a set, or None/empty for no
    labels - every pre-TASK-86 call) gets a small on-chart text label
    next to its own dot (mode "markers+text") - the caller decides
    which tickers qualify (top 20 by above-by + holdings/watchlist, or
    every plotted ticker with "Show all tickers" on). The hover text
    itself moves to Plotly's own separate `hovertext` channel so it
    never collides with the visible on-chart label.

    A capped point keeps its group's own shape/colour, with a white
    marker outline as the "shown at the cap with a marker" cue its own
    hover text spells out in words too.

    TASK 88 (owner feedback on a screen recording, 2 Dec 2026): the
    hover box was too big and covered other dots. Every trace (the
    marker groups AND the hurdle line, even though the line's own
    hoverinfo="skip" means it never actually shows one) now sets its
    own `hoverlabel` - a semi-transparent background (~60% opacity of
    that trace's own colour, via _risk_reward_hex_to_rgba()), a thin,
    also semi-transparent border, 11px font, left-aligned - so the box
    itself is both smaller (no more 7 risk-input lines/Headwind/tag,
    see _risk_reward_hover_text()) and see-through."""
    fig = go.Figure()
    holdings_set = holdings_set or set()
    watchlist_set = watchlist_set or set()
    labeled_tickers = labeled_tickers or set()

    def _is_member(p):
        return highlight and (p["ticker"] in holdings_set or p["ticker"] in watchlist_set)

    _groups = []
    if highlight:
        _groups.append((lambda p: _is_member(p), "diamond", "#a78bfa", "risk_reward_legend_member"))
    _groups.append((lambda p: p["above_line"] and not _is_member(p), "circle", "#34d399", "risk_reward_legend_above"))
    _groups.append((lambda p: not p["above_line"] and not _is_member(p), "triangle-up", "#f87171", "risk_reward_legend_below"))

    for _pred, _symbol, _color, _label_key in _groups:
        _pts = [p for p in plotted if _pred(p)]
        if not _pts:
            continue
        _any_capped = any(p["capped"] for p in _pts)
        _xs = [max(0.0, min(100.0, p["risk"] + _risk_reward_jitter(p["ticker"]))) for p in _pts]
        _labels = [p["ticker"] if p["ticker"] in labeled_tickers else "" for p in _pts]
        fig.add_trace(go.Scatter(
            x=_xs, y=[p["upside_pct_capped"] for p in _pts],
            mode="markers+text",
            marker=dict(
                symbol=_symbol, color=_color, size=11,
                line=dict(width=2, color="white") if _any_capped else dict(width=0),
            ),
            text=_labels, textposition="top center", textfont=dict(size=9, color=_color),
            hovertext=[_risk_reward_hover_text(p, lang) for p in _pts],
            hovertemplate="%{hovertext}<extra></extra>",
            name=_t(_label_key, lang),
            hoverlabel=dict(
                bgcolor=_risk_reward_hex_to_rgba(_color, 0.6),
                bordercolor=_risk_reward_hex_to_rgba(_color, 0.6),
                font=dict(size=11),
                align="left",
            ),
        ))
    _cap = top100_engine.RISK_REWARD_UPSIDE_CAP_PCT
    _hurdle_y0 = floor
    _hurdle_y100 = min(floor + slope * 100.0, _cap * 1.1)
    fig.add_trace(go.Scatter(
        x=[0, 100], y=[_hurdle_y0, _hurdle_y100], mode="lines",
        line=dict(dash="dash", color="#7f95b3", width=2),
        name=_t("risk_reward_hurdle_label", lang), hoverinfo="skip",
        hoverlabel=dict(
            bgcolor=_risk_reward_hex_to_rgba("#7f95b3", 0.6),
            bordercolor=_risk_reward_hex_to_rgba("#7f95b3", 0.6),
            font=dict(size=11),
            align="left",
        ),
    ))
    fig.update_layout(
        xaxis=dict(title=_t("risk_reward_x_axis", lang), range=[0, 100]),
        yaxis=dict(title=_t("risk_reward_y_axis", lang), range=[-20, _cap + 20]),
        margin=dict(t=30, b=10),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        height=480,
    )
    return fig


def _risk_reward_excluded_table_html(excluded_rows, lang):
    """A small HTML table under the chart (the task's own wording) -
    ticker, company name, plain-language reason - never a silent
    drop. Sorted by ticker so repeated renders are stable."""
    _rows_html = "".join(
        "<tr>"
        f"<td style='padding:4px 10px;font-weight:700;'>{html.escape(r['ticker'])}</td>"
        f"<td style='padding:4px 10px;color:#8aa0b8;'>{html.escape(r.get('company_name') or '')}</td>"
        f"<td style='padding:4px 10px;'>{html.escape(_risk_reward_excluded_reason_text(r['reason_kind'], lang))}</td>"
        "</tr>"
        for r in sorted(excluded_rows, key=lambda r: r["ticker"])
    )
    return (
        "<table style='width:100%;border-collapse:collapse;font-size:12.5px;color:#e6edf5;'>"
        "<thead><tr>"
        f"<th style='text-align:left;padding:4px 10px;color:#7f95b3;'>{html.escape(_t('col_ticker', lang))}</th>"
        f"<th style='text-align:left;padding:4px 10px;color:#7f95b3;'>{html.escape(_t('col_company', lang))}</th>"
        f"<th style='text-align:left;padding:4px 10px;color:#7f95b3;'>{html.escape(_t('col_reason', lang))}</th>"
        "</tr></thead>"
        f"<tbody>{_rows_html}</tbody>"
        "</table>"
    )


def _risk_reward_passes_filters(ticker, by_ticker, selected_markets, selected_sectors):
    """TASK 86 item 6 - True when `ticker` belongs to a selected market
    group AND a selected sector. A ticker with no sector on file (rare
    - nightly_scan.py fills this for almost every row) always passes
    the sector half, rather than vanishing from every filter combo by
    construction before the user ever touches the sector multiselect."""
    if _risk_reward_market_group(ticker) not in selected_markets:
        return False
    sector = (by_ticker.get(ticker) or {}).get("sector")
    return sector is None or sector in selected_sectors


def _risk_reward_dataframe(points, lang, show_tag=False, holdings_set=None, watchlist_set=None):
    """TASK 87 - a pandas DataFrame, one row per point in `points`
    (already sorted by the caller, upside-above-hurdle descending -
    that order is this function's own default row order, but Rank
    itself is a plain 1-based position in that list, baked in as a
    column value rather than the frame's index, so clicking any other
    column header to sort (Streamlit's own native st.dataframe
    behaviour) never renumbers it).

    Value Score/Research Score are the point's own already-computed
    `value_score`/`composite` - None (never 0) when either is
    missing on this row, so pandas/Streamlit show a blank cell and
    sort it last, matching TASK 87 item 4.

    The Tag column (holding/watchlist membership) is included only
    when `show_tag` is True - the caller's own "is this viewer logged
    in" signal, independent of whether any ticker on THIS particular
    page happens to be held/watchlisted, so a logged-in viewer with no
    holdings still gets the column (empty for every row) and a
    logged-out viewer never gets it at all."""
    holdings_set = holdings_set or set()
    watchlist_set = watchlist_set or set()
    _rows = []
    for i, p in enumerate(points, start=1):
        _row = {
            "rank": i,
            "ticker": p["ticker"],
            "company_name": p.get("company_name") or "",
            "value_score": p.get("value_score"),
            "composite": p.get("composite"),
            "risk": p["risk"],
            "upside_pct": p["upside_pct"],
            "hurdle": p["hurdle"],
            "above_by": p["above_by"],
        }
        if show_tag:
            _row["tag"] = _risk_reward_membership_text(p["ticker"], holdings_set, watchlist_set, lang)
        _rows.append(_row)
    _columns = ["rank", "ticker", "company_name", "value_score", "composite",
                "risk", "upside_pct", "hurdle", "above_by"]
    if show_tag:
        _columns.append("tag")
    return pd.DataFrame(_rows, columns=_columns)


def _risk_reward_column_config(lang, show_tag=False):
    """TASK 87 item 3 - st.column_config entries for _risk_reward_
    dataframe()'s own raw column keys, so every number column sorts
    numerically (never as text) and each header shows its own EN/ES
    label via `label=` rather than the raw dict key. Rank is itself a
    plain number column (left unformatted, no decimals) so it keeps
    sorting numerically if a viewer clicks its header, even though its
    VALUES stay fixed to the above-by-descending position computed at
    render time (TASK 87 item 2)."""
    _cfg = {
        "rank": st.column_config.NumberColumn(_t("risk_reward_col_rank", lang), format="%d"),
        "ticker": st.column_config.TextColumn(_t("col_ticker", lang)),
        "company_name": st.column_config.TextColumn(_t("col_company", lang)),
        "value_score": st.column_config.NumberColumn(_t("col_value_score", lang), format="%.1f"),
        "composite": st.column_config.NumberColumn(_t("col_research_score", lang), format="%.1f"),
        "risk": st.column_config.NumberColumn(_t("risk_reward_x_axis_short", lang), format="%.1f"),
        "upside_pct": st.column_config.NumberColumn(_t("risk_reward_col_upside", lang), format="%.0f%%"),
        "hurdle": st.column_config.NumberColumn(_t("risk_reward_col_hurdle", lang), format="%.0f%%"),
        "above_by": st.column_config.NumberColumn(_t("risk_reward_col_above_by", lang), format="%+.1f"),
    }
    if show_tag:
        _cfg["tag"] = st.column_config.TextColumn(_t("risk_reward_col_membership", lang))
    return _cfg


def _render_risk_reward_tab(enriched, lang):
    """TASK 85/86 (Director-directed, 1 Dec 2026) - "Risk vs reward":
    one scatter chart, x = Business Risk (0-100), y = % upside to
    intrinsic value, a diagonal hurdle line (floor + slope x risk,
    TASK 86 added the flat `floor`) - dots on/above the line are OK,
    below is not enough upside for the risk. `enriched` is render_
    top100_page()'s own current_pool()-only enrichment (the ASX
    extension is never included, matching top100_engine.risk_reward_
    points()'s own contract). Owner-only until top100_engine.
    top200_risk_reward_live() is on (render_top100_page()'s own _show_
    risk_reward_tab gate, same shape as every other preview tab on
    this page). No new Claude API call, no scoring/selection/rubric
    change - risk_reward_points() reads only fields already stored on
    `enriched`'s own rows; TASK 86's market/sector filters, jitter,
    holdings/watchlist highlight and ticker labels are all display-
    only on top of that same data."""
    slope = st.slider(
        _t("risk_reward_slope_label", lang), min_value=0.5, max_value=2.0,
        value=1.0, step=0.1, key="rr_slope",
    )
    floor = st.slider(
        _t("risk_reward_floor_label", lang), min_value=0, max_value=40,
        value=20, step=5, key="rr_floor",
    )

    by_ticker = {r["ticker"]: r for r in enriched}
    _markets_present = sorted({_risk_reward_market_group(r["ticker"]) for r in enriched})
    _sectors_present = sorted({r.get("sector") for r in enriched if r.get("sector")})
    c_filt1, c_filt2 = st.columns(2)
    with c_filt1:
        selected_markets = set(st.multiselect(
            _t("risk_reward_market_filter_label", lang), options=_markets_present,
            default=_markets_present, format_func=lambda m: _market_display_name(m, lang),
            key="rr_market_filter",
        ))
    with c_filt2:
        selected_sectors = set(st.multiselect(
            _t("risk_reward_sector_filter_label", lang), options=_sectors_present,
            default=_sectors_present, key="rr_sector_filter",
        ))

    result = top100_engine.risk_reward_points(enriched, slope=slope, floor=float(floor))
    plotted = [
        p for p in result["plotted"]
        if _risk_reward_passes_filters(p["ticker"], by_ticker, selected_markets, selected_sectors)
    ]
    excluded_rows = [
        r for r in result["excluded"]
        if _risk_reward_passes_filters(r["ticker"], by_ticker, selected_markets, selected_sectors)
    ]

    # TASK 86 item 4 - holdings/watchlist, logged-in viewers only; a
    # logged-out visitor gets no checkbox and no behaviour change at
    # all (holdings_set/watchlist_set stay empty, highlight stays
    # False, every group/label computation below is a no-op for them).
    email = _risk_reward_current_user_email()
    holdings_set, watchlist_set = set(), set()
    highlight = False
    if email:
        holdings_set, watchlist_set = _risk_reward_membership(email)
        highlight = st.checkbox(
            _t("risk_reward_highlight_label", lang), value=True, key="rr_highlight")

    show_all_labels = st.checkbox(
        _t("risk_reward_show_all_tickers_label", lang), value=False, key="rr_show_all_labels")

    above_count = sum(1 for p in plotted if p["above_line"])
    below_count = len(plotted) - above_count

    c1, c2, c3 = st.columns(3)
    c1.metric(_t("risk_reward_tile_above", lang), above_count)
    c2.metric(_t("risk_reward_tile_below", lang), below_count)
    c3.metric(_t("risk_reward_tile_not_plotted", lang), len(excluded_rows))

    _ranked = sorted(plotted, key=lambda p: p["above_by"], reverse=True)

    # TASK 86 item 7 - default label set: top 20 by above-by, PLUS any
    # holding/watchlist ticker regardless of rank (always labelled,
    # independent of the "Highlight" checkbox above - a holding stays
    # named even if its purple-diamond marker is switched off).
    # "Show all tickers" overrides this to every plotted ticker.
    if show_all_labels:
        labeled_tickers = {p["ticker"] for p in plotted}
    else:
        labeled_tickers = {p["ticker"] for p in _ranked[:20]} | {
            p["ticker"] for p in plotted
            if p["ticker"] in holdings_set or p["ticker"] in watchlist_set
        }

    if not plotted:
        st.caption(_t("risk_reward_empty", lang))
    else:
        fig = _risk_reward_figure(
            plotted, float(floor), slope, lang, holdings_set=holdings_set,
            watchlist_set=watchlist_set, highlight=highlight, labeled_tickers=labeled_tickers,
        )
        compounder_ui.sdd_plotly_chart(
            fig, config={"displayModeBar": False},
            text_description=_t("risk_reward_description", lang),
        )

        st.markdown(f"**{_t('risk_reward_table_heading', lang)}**")
        _show_tag = bool(email)
        _table_df = _risk_reward_dataframe(
            _ranked, lang, show_tag=_show_tag,
            holdings_set=holdings_set if _show_tag else None,
            watchlist_set=watchlist_set if _show_tag else None,
        )
        st.dataframe(
            _table_df,
            column_config=_risk_reward_column_config(lang, show_tag=_show_tag),
            hide_index=True,
            height=38 * 21,
        )

    if excluded_rows:
        with st.expander(_t("risk_reward_excluded_heading", lang, n=len(excluded_rows)), expanded=False):
            st.markdown(_risk_reward_excluded_table_html(excluded_rows, lang), unsafe_allow_html=True)


def _render_top20_australia_tab(enriched, lang, finer_industry, sort_mode, filters=None, recent_badge_map=None,
                                 quality_on_sale_rank_map=None):
    """Top 20 · Australia guaranteed-twenty (25 Sep 2026, owner-
    approved mock, "top20_australia_extended_mock.html") - a GUARANTEED
    twenty: every AUD pool row plus (point 1) the ASX extension's own
    next-best-by-Value-Score Australians. Ranked by the active sort +
    bottom-shelf rules exactly like every other tab (point 3), with an
    origin badge on every row: teal "TOP 200 · #<n>" (point 3, re-
    derived HERE from the live global pool's own Value Score ordering -
    never the stored asx_extension flag - so a company graduating
    into/out of the global 100 flips the badge automatically) or
    violet "ASX EXTENSION". The global tabs (Mixed/USA/Full 100), the
    homepage teaser and the changes strip are all UNTOUCHED - they
    read `enriched` (i.e. _enriched_pool()) alone, which never
    contains an extension row; this function is the only one that also
    reads _enriched_asx_extension().

    `filters` (Top 100 filter row, 1 Oct 2026): applied the same way as
    every other tab - after rank is assigned to this tab's own combined
    (pool + extension) list, never touching the bottom shelf.

    `recent_badge_map` (TASK 30, Part A): {ticker: badge_html}, keyed
    over the FULL universe (global pool + ASX extension) by the caller
    - so an extension-only ticker's badge is found here too, even
    though it's never a key `enriched` alone would carry.

    `quality_on_sale_rank_map` (TASK 59, Director-directed, 14 Nov
    2026): see _render_top20_tab()'s own docstring - same param, same
    "None/empty renders no cross-list chip at all" default."""
    recent_badge_map = recent_badge_map or {}
    quality_on_sale_rank_map = quality_on_sale_rank_map or {}
    pool_au = [r for r in enriched if r["currency"] == "AUD"]
    extension = _enriched_asx_extension()
    combined = pool_au + extension

    global_pool_tickers = {r["ticker"] for r in enriched}
    global_ranks = _global_value_score_ranks(enriched)

    def origin_badge(row):
        ticker = row["ticker"]
        if ticker in global_pool_tickers:
            return _origin_pool_badge_html(global_ranks[ticker], lang)
        return _origin_extension_badge_html(lang)

    rows = _sort_and_gate_rated(combined, sort_mode)
    if not rows:
        st.caption(_t("empty_tab", lang))
    else:
        ranked = _ranked_rows_after_filters(rows, filters)
        if not ranked:
            st.caption(_t("filter_no_matches", lang))
        else:
            for i, row in ranked:
                _qos_rank = quality_on_sale_rank_map.get(row["ticker"])
                _render_row(i, row, lang, finer_industry.get(row["ticker"]), sort_mode,
                            origin_badge_html=origin_badge(row),
                            recent_badge_html=recent_badge_map.get(row["ticker"]),
                            cross_list_chip_html=(
                                _cross_list_chip_html("quality_on_sale", _qos_rank, lang)
                                if _qos_rank is not None else None
                            ))

    if sort_mode != SORT_VALUE_TODAY:
        if top100_engine.is_backfill_live():
            # COMMIT 3 - same reasoning as _render_full100_tab()'s own
            # switch-ON branch, filtered to .AX set-aside rows only
            # (this tab's own AU-only scope).
            _render_not_rated_section(
                [r for r in top100_store.current_backfill_set_aside() if r["ticker"].endswith(".AX")], lang)
        else:
            shelf_rows = sorted(
                (r for r in combined if r["composite"] is None),
                key=_key_value_score,
            )
            _render_bottom_shelf(shelf_rows, lang, origin_badge_fn=origin_badge,
                                  recent_badge_map=recent_badge_map)


# Bottom-shelf chip colours (point 3) - exact hex values from the mock's
# own .chipn (AWAITING - neutral grey-blue) and .chipw (NOT RATED -
# amber "insufficient record" warning) classes.
_SHELF_CHIP_AWAITING = ("#1a2333", "#2a3f63", "#7f95b3")
_SHELF_CHIP_NOT_RATED = ("#2a2413", "#7c5e10", "#fbbf24")


def _shelf_status(row, lang):
    """(status, caption) for one pool row - status is "awaiting" (no
    score exists yet under the current rubric at all, score_row is
    None) or "not_rated" (score_row exists but the model declined to
    score it - >= NOT_RATED_MIN_NULLS null dimensions). TASK 81
    (Director-directed, owner-approved, 28 Nov 2026): factored out of
    _shelf_row_html() below so _changes_strip()'s own "Awaiting first
    score"/"Not rated" split uses this EXACT classification - before
    this task, _changes_strip() had its own second copy of this
    decision (score_row is None OR score_row.get("not_rated")) that
    lumped BOTH cases into one "Awaiting first score" row, showing a
    genuinely NOT RATED ticker under the wrong label (verified live 28
    Nov 2026: SKS.AX/SLDE/PXED/ORE.AX/SHA.AX/ESP).

    caption is the same per-ticker reason text _shelf_row_html() has
    always shown - see that function's own (now mostly historical)
    docstring for the full reasoning behind each of the 3 "awaiting"
    reasons (TASK 80) and the degenerate-response "not_rated" variant."""
    score_row = row.get("score_row")
    if score_row is None:
        failure = row.get("score_failure")
        if failure and top100_engine._failure_exhausted(failure):
            caption = _t("shelf_caption_scoring_failed", lang)
        else:
            nights_held = row.get("presence_nights", 0)
            if nights_held < top100_engine.NEWCOMER_PERSISTENCE_NIGHTS:
                caption = _t(
                    "shelf_caption_awaiting_newcomer", lang,
                    n=max(1, nights_held), total=top100_engine.NEWCOMER_PERSISTENCE_NIGHTS,
                )
            elif ai_auth_state.is_failing():
                _last_fail = ai_auth_state.last_failure_at()
                caption = _t(
                    "shelf_caption_awaiting_delayed", lang,
                    date=(_last_fail or "")[:10],
                )
            else:
                caption = _t("shelf_caption_awaiting_queued", lang)
        return "awaiting", caption
    if score_row.get("degenerate_accepted"):
        # Degenerate-response guard (3 Oct 2026, owner-directed): this
        # row was accepted as NOT RATED only after a second consecutive
        # sentinel-filled (degenerate) response - see top100_engine.py's
        # _save_degenerate_as_not_rated(). Flag it distinctly so the
        # owner can tell "model genuinely declined" apart from "model
        # returned a template twice".
        caption = _t("shelf_caption_not_rated", lang) + " " + _t("shelf_caption_degenerate_x2", lang)
    else:
        caption = _t("shelf_caption_not_rated", lang)
    return "not_rated", caption


def _shelf_row_html(row, lang, origin_badge_html=None, recent_badge_html=None):
    """One bottom-shelf row (point 3) - a compact chip+ticker+stats
    line, never the full dimension-chip card _render_row() draws
    (there are no dimensions to show). Two distinct chip variants:
    "⏳ AWAITING" when score_row is None entirely (never submitted/
    ingested - a genuine newcomer, OR a ticker that has permanently
    failed scoring under this rubric, see below), "◇ NOT RATED" when
    score_row exists but the model declined to score it (>=
    NOT_RATED_MIN_NULLS null dimensions) - the task's own explicit
    distinction.

    Scoring-failed caption (audit fixes, Commit 1, 30 Sep 2026, owner-
    directed; reason-aware exhaustion check, Commit A1, 5 Oct 2026):
    when score_row is None AND row["score_failure"] is exhausted per
    top100_engine._failure_exhausted() (TOP100_FAILURE_MAX_ATTEMPTS
    for most reasons, TOP100_REQUEST_BLANK_MAX_RETRIES for "request_
    blank") under the CURRENT rubric, the chip stays the same AWAITING chip (this
    ticker genuinely has no score, same as any other newcomer) but the
    caption changes to name the real reason - otherwise a reader would
    be told this ticker will be "scored automatically at the next
    nightly run", which is false once _unscored_tickers() has
    permanently stopped re-selecting it for this rubric.

    `origin_badge_html` (Top 20 Australia guaranteed-twenty): None on
    every other tab; Australia's own caller passes its badge so even
    an unrated extension member is clearly marked.

    `recent_badge_html` (TASK 30, Part A): the same "Recently added"
    pill _render_row() can carry, now also reachable from the bottom
    shelf - an unrated newcomer is exactly the kind of row this badge
    should still mark.

    AWAITING caption, 3 real reasons (TASK 80, Director-directed,
    owner-approved, 27 Nov 2026 - the incident: every nightly Top 200
    AI batch from 21-26 Nov 2026 failed with "401 invalid x-api-key",
    so Selection kept adding companies to the pool with no way to ever
    get scored while the key stayed broken, and every one of them was
    told the same "scored once it has held a pool slot for 5
    consecutive nights" line regardless of how long it had actually
    been waiting or why):
      - held < NEWCOMER_PERSISTENCE_NIGHTS nights -> still a genuine
        newcomer on probation: "scored after {n} nights in the pool
        (night {this many} of {n})".
      - {n}+ nights held, the key is currently healthy (ai_auth_state.
        is_failing() False) -> "queued for tonight's scoring run".
      - {n}+ nights held AND the last Anthropic auth attempt failed
        (ai_auth_state.is_failing() True) -> "scoring delayed - last
        run failed (<date>)", using ai_auth_state.last_failure_at()'s
        own date - this is the exact case the 12 companies stuck
        waiting during the incident should have shown, instead of the
        misleading newcomer-probation wording.
    The pre-existing exhausted-failure case (a ticker this rubric has
    permanently given up retrying) is UNCHANGED - it stays "scoring
    failed — will retry after the next rubric change" either way,
    since that's a different, rubric-level reason with nothing to do
    with the AI key.

    TASK 81 (Director-directed, owner-approved, 28 Nov 2026): the
    actual chip/caption decision now lives in _shelf_status() below -
    this function just renders it - so _changes_strip()'s own "Awaiting
    first score"/"Not rated" split can use the EXACT SAME classification
    instead of a second, independently-maintained copy that used to lump
    a genuinely NOT RATED ticker into "Awaiting first score" too (the
    bug this task fixes - verified live 28 Nov 2026: SKS.AX/SLDE/PXED/
    ORE.AX/SHA.AX/ESP showed as "Awaiting first score" in the strip but
    NOT RATED in the shelf directly below it)."""
    status, caption = _shelf_status(row, lang)
    if status == "awaiting":
        chip = _shelf_chip_html(_t("shelf_chip_awaiting", lang), *_SHELF_CHIP_AWAITING)
    else:
        chip = _shelf_chip_html(_t("shelf_chip_not_rated", lang), *_SHELF_CHIP_NOT_RATED)
    ticker = row["ticker"]
    badge_html = (origin_badge_html or "") + (recent_badge_html or "")
    mos_html = ""
    if row.get("mos_pct") is not None:
        _mos_text = snapshot_store.display_mos_pct(row["mos_pct"], _mos_unreliable(row), fmt="{:.1f}%", lang=lang)
        mos_html = (
            f" · {html.escape(_t('col_mos', lang))}: "
            f"<b style='color:#e6edf5;'>{html.escape(_mos_text)}</b>"
        )
    stale_chip = _stale_valuation_chip_html(row, lang)
    dcf_unreliable_chip = _dcf_unreliable_chip_html(row, lang)
    quality_exception_chip = _quality_exception_chip_html(row, lang)
    support_chip = _support_chip_html(row, lang)
    return (
        # TASK 80 (27 Nov 2026, item 7 - CONFIRMED layout bug): flex-
        # wrap:wrap let the "Recently added" badge (a sizable inline-
        # flex pill - see _recent_added_badge_html()) push the LAST
        # flex child, this row's own reason caption, onto its own new
        # line on a row that carries that badge (e.g. IESC/VIRT/AII/
        # FOXA/ESP). nowrap + an overflow-x scroll keeps every child -
        # chip, ticker, badges, value score, caption - on the SAME line
        # always; a row that's genuinely too wide for the viewport
        # scrolls horizontally instead of wrapping, never drops its
        # reason text onto a second line.
        "<div style='display:flex;gap:10px;align-items:baseline;font-size:12.5px;"
        "padding:4px 0;color:#8aa0b8;flex-wrap:nowrap;overflow-x:auto;'>"
        + chip + stale_chip + dcf_unreliable_chip + quality_exception_chip + support_chip +
        f"<a href='/deep-dive?ticker={html.escape(ticker)}' target='_self' "
        "style='color:#2dd4bf;font-weight:800;font-size:13px;text-decoration:none;"
        "white-space:nowrap;'>"
        f"{html.escape(ticker)}</a>"
        + badge_html +
        f"<span style='white-space:nowrap;'>{html.escape(_t('col_value_score', lang))}: "
        f"<b style='color:#e6edf5;'>{row['value_score']:.1f}</b>{mos_html}</span>"
        f"<span style='color:#5b7290;font-size:11px;white-space:nowrap;'>{html.escape(caption)}</span>"
        "</div>"
        # TASK 108B (Director-directed): the card box, as its own
        # sibling block right below this row (never inside the row's
        # own single-line flex container) - "the box never disappears"
        # rule, even on this no-dimensions shelf row.
        + temp_setback_render.card_box_html(ticker, lang)
        + estimate_revision_render.forecast_line_html(ticker, lang)
    )


def _render_bottom_shelf(shelf_rows, lang, origin_badge_fn=None, recent_badge_map=None):
    """Full 100's (and Australia's own) labelled bottom-shelf section
    (point 3) - companies with no Research Score can't be interleaved
    with rated ones, so they sit here, ordered by Value Score among
    themselves (already the caller's own sort key). Renders nothing
    when there's nothing to shelve. `origin_badge_fn` (Top 20 Australia
    guaranteed-twenty): None on Full 100; Australia's own caller passes
    a row->badge-html function. `recent_badge_map` (TASK 30, Part A):
    {ticker: badge_html} - None/missing ticker renders no badge,
    same per-ticker dict-lookup convention finer_industry already
    uses everywhere else on this page."""
    if not shelf_rows:
        return
    recent_badge_map = recent_badge_map or {}
    rows_html = "".join(
        _shelf_row_html(r, lang, origin_badge_html=(origin_badge_fn(r) if origin_badge_fn else None),
                         recent_badge_html=recent_badge_map.get(r["ticker"]))
        for r in shelf_rows
    )
    st.markdown(
        "<div style='border:1px dashed #2a3f63;border-radius:12px;padding:12px 16px;margin-top:16px;'>"
        "<h3 style='margin:0 0 8px;font-size:12px;color:#8aa0b8;letter-spacing:.05em;"
        f"text-transform:uppercase;'>{html.escape(_t('shelf_heading', lang))}</h3>"
        + rows_html +
        "</div>",
        unsafe_allow_html=True,
    )


def _not_rated_row_detail(row, latest, failures):
    """COMMIT 3 of instruction_top200_unrated_and_blank_replies_
    combined.md (5 Oct 2026) - {"ticker", "company_name", "market",
    "date", "reason_key", "degenerate"} for one set-aside pool row
    (top100_store.current_backfill_set_aside()' own shape). Reuses
    EXACTLY the same score_row/score_failure reason branches _shelf_
    row_html() already uses for an ordinary NOT RATED/AWAITING shelf
    row - the task's own "reuse whatever reason text today's NOT RATED
    row already shows, do not write new explanatory text per company"
    instruction - rather than inventing a second reason vocabulary.
    `date` is the score's own scored_at for a genuine NOT RATED
    (model's judgement or degenerate-accepted), or the failure's own
    failed_at for an exhausted failure with no score row at all."""
    ticker = row["ticker"]
    score_row = latest.get(ticker)
    failure = failures.get(ticker)
    if score_row is not None:
        degenerate = bool(score_row.get("degenerate_accepted"))
        return {
            "ticker": ticker, "company_name": row.get("company_name"),
            "market": peer_context.market_for(ticker),
            "date": score_row.get("scored_at"),
            "reason_key": "shelf_caption_not_rated", "degenerate": degenerate,
        }
    return {
        "ticker": ticker, "company_name": row.get("company_name"),
        "market": peer_context.market_for(ticker),
        "date": failure.get("failed_at") if failure else None,
        "reason_key": "shelf_caption_scoring_failed", "degenerate": False,
    }


def _not_rated_row_html(detail, lang):
    """One row of the public "Not rated" section (COMMIT 3) - ticker,
    company, market and date, plus the reused reason caption (see
    _not_rated_row_detail()'s own docstring) - never a new per-company
    explanation."""
    reason = _t(detail["reason_key"], lang)
    if detail["degenerate"]:
        reason = reason + " " + _t("shelf_caption_degenerate_x2", lang)
    date_text = (detail["date"] or "")[:10]
    return (
        "<div style='display:flex;gap:10px;align-items:baseline;font-size:12.5px;"
        "padding:4px 0;color:#8aa0b8;flex-wrap:wrap;'>"
        f"<a href='/deep-dive?ticker={html.escape(detail['ticker'])}' target='_self' "
        "style='color:#2dd4bf;font-weight:800;font-size:13px;text-decoration:none;'>"
        f"{html.escape(detail['ticker'])}</a>"
        f"<span>{html.escape(detail['company_name'] or detail['ticker'])}</span>"
        f"<span style='color:#5b7290;'>{html.escape(detail['market'])}</span>"
        f"<span style='color:#5b7290;'>{html.escape(date_text)}</span>"
        f"<span style='color:#5b7290;font-size:11px;'>{html.escape(reason)}</span>"
        "</div>"
        # TASK 108B (Director-directed): the card box, as its own
        # sibling block - same "never disappears" rule as every other
        # Top 200 row/card.
        + temp_setback_render.card_box_html(detail["ticker"], lang)
        + estimate_revision_render.forecast_line_html(detail["ticker"], lang)
    )


def _render_not_rated_section(set_aside_rows, lang):
    """COMMIT 3 of instruction_top200_unrated_and_blank_replies_
    combined.md (5 Oct 2026, Director-directed, switch TOP200_
    BACKFILL_LIVE) - the public "Not rated" section: collapsed by
    default (st.expander, matching this page's own existing
    collapsible-section convention - see the methodology/"why here"
    sections), containing the set-aside companies in two groups
    ("Not enough information to rate" for UNRATED_MODEL, "Could not
    be rated" for UNRATED_FAILED). An empty group is not shown; if
    both are empty the whole section is not shown. Called ONLY from a
    switch-ON branch - with the switch OFF `set_aside_rows` is always
    [] (top100_store.current_backfill_set_aside() returns [] when no
    row was ever saved with backfill_set_aside=1), so this function is
    never even reached with the switch OFF, let alone rendering
    anything - the "byte-identical to 007d669" guarantee holds by
    construction, not by an empty-input no-op alone."""
    if not set_aside_rows:
        return
    latest = top100_store.latest_scores_for_model(top100_engine.MODEL_TOP100, top100_engine.RUBRIC_VERSION)
    failures = top100_store.score_failures_for_model(top100_engine.MODEL_TOP100, top100_engine.RUBRIC_VERSION)
    details = [_not_rated_row_detail(r, latest, failures) for r in set_aside_rows]
    model_group = [d for d in details if d["reason_key"] == "shelf_caption_not_rated" and not d["degenerate"]]
    failed_group = [d for d in details if d["reason_key"] == "shelf_caption_scoring_failed" or d["degenerate"]]
    if not model_group and not failed_group:
        return
    with st.expander(_t("not_rated_section_heading", lang), expanded=False):
        st.caption(_t("not_rated_section_caption", lang))
        if model_group:
            st.markdown(f"**{html.escape(_t('not_rated_group_model_heading', lang))}**")
            st.caption(_t("not_rated_group_model_caption", lang))
            st.markdown(
                "".join(_not_rated_row_html(d, lang) for d in sorted(model_group, key=lambda d: d["ticker"])),
                unsafe_allow_html=True,
            )
        if failed_group:
            st.markdown(f"**{html.escape(_t('not_rated_group_failed_heading', lang))}**")
            st.caption(_t("not_rated_group_failed_caption", lang))
            st.markdown(
                "".join(_not_rated_row_html(d, lang) for d in sorted(failed_group, key=lambda d: d["ticker"])),
                unsafe_allow_html=True,
            )


# TASK 83 (Director-directed, 28 Nov 2026, CIG case): top100_engine.
# pool_changes()'s "excluded_rule" dropped reason names which PRE-
# RANKING rule removed a ticker (one of the 4 real values _record_
# excluded() in top100_engine._build_best_by_ticker() ever writes) -
# mapped to a plain-English/Spanish phrase here, same i18n-key-map
# convention as _DROPPED_REASON_I18N_KEYS below. An unrecognized rule
# (a future rule added there without this map being updated) falls
# back to the raw rule string rather than crashing or showing blank.
_EXCLUDE_RULE_I18N_KEYS = {
    "stale": "exclude_rule_stale",
    "dcf_unreliable": "exclude_rule_dcf_unreliable",
    "fund": "exclude_rule_fund",
    "fallback_financials": "exclude_rule_fallback_financials",
    "dedupe": "exclude_rule_dedupe",
}


def _exclude_rule_label(rule, lang):
    key = _EXCLUDE_RULE_I18N_KEYS.get(rule)
    return _t(key, lang) if key else (rule or "")


# Top 100 Commit 5 (25 Sep 2026, owner-reported, industry mock) - a
# dropped ticker's reason, genuinely localized in Spanish rather than
# interpolating a raw English sentence (the old bullet-list's own
# behaviour).
#
# TASK 83 (Director-directed, 28 Nov 2026, CIG case - CONFIRMED BUG):
# pool_changes() used to return ONE fixed English sentence per dropped
# ticker ("still scanned, but its Value Score fell outside the top
# 200" for every still-scanned ticker, regardless of WHY it actually
# left) - so a ticker a pre-ranking rule (DCF-unreliable/fund/
# fallback-financials/dedupe) removed before ranking ever happened
# showed the exact same cutoff-churn wording as genuine Value-Score
# churn, with no way to tell them apart (CIG's own real reason, 27 Nov
# 2026, couldn't be found from this text at all). pool_changes() now
# returns a structured dict per dropped ticker ("reason_kind" plus
# whatever data that kind needs - see that function's own docstring)
# instead of a pre-formatted sentence, and this function builds the
# final localized text from it.
_DROPPED_REASON_I18N_KEYS = {
    "delisted": "changes_strip_reason_delisted",
    "below_cutoff_unknown": "changes_strip_reason_cutoff_unknown",
}


def _dropped_reason_text(d, lang):
    kind = d.get("reason_kind")
    if kind == "below_cutoff":
        return _t(
            "changes_strip_reason_cutoff", lang,
            score=f"{d['value_score']:.1f}", cutoff=f"{d['cutoff']:.1f}",
        )
    if kind == "excluded_rule":
        return _t("changes_strip_reason_excluded", lang, rule=_exclude_rule_label(d.get("rule"), lang))
    key = _DROPPED_REASON_I18N_KEYS.get(kind, "changes_strip_reason_delisted")
    return _t(key, lang)


def _new_chip_reason_text(d, lang):
    """TASK 89 (Director-directed, Director-verified, 2 Dec 2026):
    give a "new" chip the same score/cut-off tooltip a dropped chip
    has had since TASK 83, instead of none at all. `d` is one of
    pool_changes()["new"]'s own {"ticker", "value_score", "cutoff"}
    dicts. Same number formatting as _dropped_reason_text()'s own
    "below_cutoff" text (1 decimal). Falls back to a plain "entered
    tonight" line - no numbers - whenever either value is missing,
    rather than ever showing a blank or a fabricated gap."""
    if d.get("value_score") is None or d.get("cutoff") is None:
        return _t("changes_strip_reason_new_unknown", lang)
    gap = d["value_score"] - d["cutoff"]
    return _t(
        "changes_strip_reason_new", lang,
        score=f"{d['value_score']:.1f}", cutoff=f"{d['cutoff']:.1f}", gap=f"{gap:+.1f}",
    )


def _changes_chip_html(text, variant, tooltip=None):
    """One ticker chip for the compact changes strip - variant is
    "new"/"drop"/"wait"/"not_rated" (TASK 81, Director-directed,
    owner-approved, 28 Nov 2026 - the new grey row for a ticker the
    model has already declined to score, split out of "wait" which
    used to wrongly include it), exact color tokens from the owner-
    approved mock (top100_changes_industry_mock.html) for new/drop/
    wait; "not_rated" reuses "drop"'s own grey (both are neutral,
    non-actionable info, never amber "waiting on something")."""
    colors = {
        "new": ("#10312d", "#14532d", "#34d399"),
        "drop": ("#101a2e", "#1f3352", "#8aa0b8"),
        "wait": ("#2a2413", "#7c5e10", "#fbbf24"),
        "not_rated": ("#101a2e", "#1f3352", "#8aa0b8"),
    }
    bg, border, color = colors[variant]
    title_attr = f" title='{html.escape(tooltip)}'" if tooltip else ""
    return (
        "<span style='display:inline-block;border-radius:999px;padding:2px 10px;"
        f"font-size:11.5px;font-weight:700;cursor:default;background:{bg};"
        f"border:1px solid {border};color:{color};'{title_attr}>{html.escape(text)}</span>"
    )


def _changes_row_html(label_text, label_variant, chips_html, is_last):
    """One label+chips row of the compact strip - the label column is a
    fixed-width uppercase caption (mock: flex:0 0 150px), chips wrap
    freely next to it. No bottom border on the strip's last row (mock's
    own .chg-row:last-child rule - inline styles can't select
    ":last-child", so the caller tells us)."""
    label_colors = {"new": "#34d399", "drop": "#8aa0b8", "wait": "#fbbf24", "not_rated": "#8aa0b8"}
    border = "" if is_last else "border-bottom:1px solid #14243d;"
    return (
        f"<div style='display:flex;align-items:flex-start;gap:10px;padding:7px 0;{border}'>"
        f"<span style='flex:0 0 150px;font-size:11.5px;font-weight:700;letter-spacing:.04em;"
        f"text-transform:uppercase;padding-top:3px;color:{label_colors[label_variant]};'>"
        f"{html.escape(label_text)}</span>"
        f"<span style='display:flex;flex-wrap:wrap;gap:6px;'>{chips_html}</span>"
        "</div>"
    )


def _changes_strip(enriched, lang):
    """Top 100 Commit 5 (25 Sep 2026, owner-reported, industry mock):
    "What changed" collapsed from a ~14-line bullet list into one
    compact 3-row chip strip - New (green) / Dropped (grey, hover for
    reason) / Awaiting first score (amber, hover explains why). Purely
    a rendering change: reuses top100_engine.pool_changes() and the
    exact same top-20-by-Value-Score computation unchanged (see this
    function's own git history for the original, identical bullet-list
    version of this logic) - zero touch to _SYSTEM_PROMPT, DIMENSIONS,
    weights, RUBRIC_VERSION or any cache key, so no existing score is
    invalidated or resubmitted and this costs nothing in API spend.
    Rows with zero entries are omitted entirely (never an empty
    "New (0)" row).

    Selection-rule-change suppression (30 Sep 2026, owner-directed):
    when current_pool() was chosen under a DIFFERENT selection rule
    than previous_pool() (top100_engine.POOL_SELECTION_RULE tagged on
    every row, e.g. the freshness-fix deploy that introduced
    "freshest_v1") the New/Dropped/Awaiting diff below would be
    comparing two pools picked by different rules - an artificial,
    meaningless changes list for one night only. Rendered as a single
    caption instead, exactly once (the very next selection run tags
    previous_pool() with the same rule too, so this never fires
    again).

    TASK 81 (Director-directed, owner-approved, 28 Nov 2026 - CONFIRMED
    BUG, verified live 28 Nov 2026): this used to lump "score_row is
    None" (genuinely awaiting) and "score_row.get('not_rated')"
    (the model already declined to score it) into ONE "Awaiting first
    score" row with one generic 5-night tooltip for every chip -
    SKS.AX/SLDE/PXED/ORE.AX/SHA.AX/ESP showed "Awaiting first score"
    here but "NOT RATED" in the shelf directly below, and every
    waiting ticker's tooltip said the same thing regardless of how
    long it had actually been waiting or why. Now uses _shelf_status()
    - the SAME classification + per-ticker caption the shelf itself
    uses - split into two rows: "awaiting" tickers stay in "Awaiting
    first score (n)"; "not_rated" tickers get their own new grey
    "Not rated (n)" row. Each chip's own tooltip is now that specific
    ticker's own caption (night N of 5 / queued / delayed-by-key-
    failure / not rated), never one generic line shared by every
    chip. `enriched` must carry "score_failure"/"presence_nights" per
    row (its only real caller, page_top100()'s own _enriched_pool(),
    already does - see that function's own docstring).

    TASK 89 (Director-directed, Director-verified, 2 Dec 2026): a
    "new" chip now gets a tooltip too (_new_chip_reason_text()) - the
    same score/cut-off story a dropped chip has had since TASK 83,
    instead of none at all.

    TASK 99b item 2 (11 Dec 2026): the actual new/dropped/awaiting/
    not-rated computation below is now _changes_strip_data() (pure,
    no rendering), and the "different selection rule last night"
    suppression is now _changes_rule_changed() - both extracted so
    the per-country/market-tab boxes (TASK 99b item 3,
    _render_changes_boxes()) can reuse the SAME checks/lists rather
    than re-deriving them; the rendering tail is now _render_changes_
    rows_box(), reused by those same boxes. Zero behaviour change
    here - this function's own output is byte-identical to before
    this extraction."""
    if _changes_rule_changed(enriched):
        st.caption(_t("changes_strip_rule_changed", lang))
        return

    new, dropped, awaiting_chips, not_rated_chips = _changes_strip_data(enriched, lang)
    _render_changes_rows_box(new, dropped, awaiting_chips, not_rated_chips, lang)


def _changes_rule_changed(enriched):
    """TASK 99b item 2 (11 Dec 2026): the same "current_pool() was
    selected under a DIFFERENT rule than previous_pool()" suppression
    _changes_strip() has always applied to the Top 200 box (see that
    function's own docstring, "Selection-rule-change suppression") -
    extracted so every OTHER Top-200-pool-derived box (TASK 99b's
    country/market tab boxes, which filter the SAME current/previous
    pool diff) suppresses in lockstep for the one night this fires,
    rather than rendering a stale/misleading comparison."""
    previous = top100_store.previous_pool()
    if previous and enriched:
        current_rule = enriched[0].get("pool_selection_rule")
        previous_rule = previous[0].get("pool_selection_rule")
        if current_rule and current_rule != previous_rule:
            return True
    return False


def _changes_strip_data(enriched, lang):
    """TASK 99b item 2 (11 Dec 2026): the new/dropped/awaiting/not-
    rated lists _changes_strip() itself computes - top100_engine.
    pool_changes() for new/dropped, the top-20-by-Value-Score _shelf_
    status() loop for awaiting/not-rated - extracted into its own pure
    function (no st.* calls) so a country/market tab's own "what
    changed" box can filter these SAME lists down to its own company
    set (_country_tab_member()) instead of re-deriving them a second
    time. Returns (new, dropped, awaiting_chips, not_rated_chips) -
    `new`/`dropped` are top100_engine.pool_changes()'s own dicts,
    `awaiting_chips`/`not_rated_chips` are (ticker, caption) pairs,
    exactly the shapes _changes_strip() always built inline here."""
    changes = top100_engine.pool_changes()
    new, dropped = changes["new"], changes["dropped"]

    top20_by_value = sorted(enriched, key=lambda r: r["value_score"], reverse=True)[:20]
    awaiting_chips = []
    not_rated_chips = []
    for r in top20_by_value:
        # TASK 81a (Director-directed, 28 Nov 2026 - CONFIRMED BUG):
        # _shelf_status() returns "not_rated" for ANY row with a
        # score_row, including a genuinely RATED one - safe inside the
        # shelf (only unrated rows ever reach it there), but this loop
        # runs over the top 20 of the FULL enriched pool by Value
        # Score, so a rated company sitting in that top 20 would be
        # wrongly listed under "Not rated" without this guard. Skip any
        # row that already has a real score (score_row exists and
        # not_rated is falsy) before classifying it at all.
        score_row = r.get("score_row")
        if score_row is not None and not score_row.get("not_rated"):
            continue
        status, caption = _shelf_status(r, lang)
        if status == "awaiting":
            awaiting_chips.append((r["ticker"], caption))
        elif status == "not_rated":
            not_rated_chips.append((r["ticker"], caption))
    return new, dropped, awaiting_chips, not_rated_chips


def _render_changes_rows_box(new, dropped, awaiting_chips, not_rated_chips, lang, show_heading=True):
    """TASK 99b item 2 (11 Dec 2026): the actual "what changed" box
    body - New/Dropped/Awaiting first score/Not rated rows, each
    chip's own tooltip, the same card HTML - extracted from _changes_
    strip() so it can be reused without duplicating this markup.
    Byte-identical output to what _changes_strip() always rendered,
    for its own unchanged call (show_heading defaults True).

    `show_heading` (TASK 99c, 12 Dec 2026): False when the CALLER
    already renders its own title above this (the unified changes-box
    selector's own "<heading> · <option>" line) - skips this
    function's own bare heading so the box never shows two headings
    stacked on top of each other."""
    if not new and not dropped and not awaiting_chips and not not_rated_chips:
        st.caption(_t("changes_none", lang))
        return

    if show_heading:
        st.markdown(f"**{_t('changes_heading', lang)}**")

    rows = []
    if new:
        chips = "".join(
            _changes_chip_html(d["ticker"], "new", tooltip=_new_chip_reason_text(d, lang))
            for d in new
        )
        rows.append((_t("changes_strip_new_label", lang, n=len(new)), "new", chips))
    if dropped:
        chips = "".join(
            _changes_chip_html(d["ticker"], "drop", tooltip=_dropped_reason_text(d, lang))
            for d in dropped
        )
        rows.append((_t("changes_strip_dropped_label", lang, n=len(dropped)), "drop", chips))
    if awaiting_chips:
        chips = "".join(_changes_chip_html(t, "wait", tooltip=caption) for t, caption in awaiting_chips)
        rows.append((_t("changes_strip_awaiting_label", lang, n=len(awaiting_chips)), "wait", chips))
    if not_rated_chips:
        chips = "".join(
            _changes_chip_html(t, "not_rated", tooltip=caption) for t, caption in not_rated_chips
        )
        rows.append((_t("changes_strip_not_rated_label", lang, n=len(not_rated_chips)),
                     "not_rated", chips))

    rows_html = "".join(
        _changes_row_html(label, variant, chips, is_last=(i == len(rows) - 1))
        for i, (label, variant, chips) in enumerate(rows)
    )
    st.markdown(
        "<div style='background:#0e1930;border:1px solid #1f3352;border-radius:12px;"
        "padding:16px 20px;margin-bottom:8px;'>"
        + rows_html
        + "<div style='color:#5b7290;font-size:11px;margin-top:9px;line-height:1.55;'>"
        + html.escape(_t("changes_strip_caption", lang,
                         n=top100_engine.NEWCOMER_PERSISTENCE_NIGHTS)) + "</div>"
        "</div>",
        unsafe_allow_html=True,
    )


def _render_qos_changes_box(lang, show_heading=True):
    """TASK 99: the Quality on sale option's own "what changed" content
    - same visual style as _changes_strip() above (reuses its exact
    row/chip HTML helpers), diffing top100_store's OWN stored top100_
    qos_pool snapshots (top100_engine.qos_changes()) rather than
    recomputing quality_on_sale_candidates() live - cheap. This
    function itself is only ever called once the SELECTOR has already
    decided to offer/show the Quality on sale option - the gate on
    whether that happens lives one level up, in _render_changes_box_
    selector()'s own `show_qos` param (TASK 99c fix, Director review
    12 Dec 2026: the same _show_quality_on_sale_tab gate the Quality
    on sale TAB itself uses - not the original draft's "always
    offered regardless of that tab's own gate"; see that function's
    own docstring). No per-ticker drop reason exists for Quality on
    sale (unlike the Top 200 box) - see qos_changes()'s own docstring.

    `show_heading` (TASK 99c): False when the caller (the unified
    selector) already rendered its own "<heading> · Quality on sale"
    title above this - skips this function's own bare heading."""
    changes = top100_engine.qos_changes()
    new, dropped = changes["new"], changes["dropped"]
    if not new and not dropped:
        st.caption(_t("changes_none", lang))
        return
    if show_heading:
        st.markdown(f"**{_t('changes_heading', lang)}**")
    rows = []
    if new:
        chips = "".join(
            _changes_chip_html(d["ticker"], "new",
                                tooltip=_t("recent_added_chip", lang, date=d["date_joined"]))
            for d in new
        )
        rows.append((_t("changes_strip_new_label", lang, n=len(new)), "new", chips))
    if dropped:
        chips = "".join(_changes_chip_html(d["ticker"], "drop") for d in dropped)
        rows.append((_t("changes_strip_dropped_label", lang, n=len(dropped)), "drop", chips))
    rows_html = "".join(
        _changes_row_html(label, variant, chips, is_last=(i == len(rows) - 1))
        for i, (label, variant, chips) in enumerate(rows)
    )
    st.markdown(
        "<div style='background:#0e1930;border:1px solid #1f3352;border-radius:12px;"
        "padding:16px 20px;margin-bottom:8px;'>" + rows_html + "</div>",
        unsafe_allow_html=True,
    )


def _render_rising_stars_changes_box(lang, show_heading=True):
    """TASK 99: the Rising Stars option's own "what changed" content -
    same visual style as _changes_strip()/_render_qos_changes_box()
    above, diffing rising_stars_store's own saved runs (rising_stars_
    engine.rising_stars_changes() - TASK 90f's get_saved_run()/get_
    previous_saved_run(), never recomputing ranked_rising_stars()
    live).

    TASK 99c (12 Dec 2026): fewer than 2 saved runs yet is now told
    apart from "2 runs, genuinely no diff" - rising_stars_changes()
    itself returns the SAME empty {"new": [], "dropped": []} shape
    for both cases, which would otherwise show the same generic "no
    changes" caption for a ticker set that's simply never been
    compared yet. Checking get_saved_run()/get_previous_saved_run()
    directly first lets this show the task's own explicit "changes
    show after the second nightly run" caption instead, only when
    that's actually why there's nothing to show.

    `show_heading` (TASK 99c): False when the caller (the unified
    selector) already rendered its own "<heading> · Rising Stars"
    title above this - skips this function's own bare heading."""
    if not rising_stars_store.get_saved_run() or not rising_stars_store.get_previous_saved_run():
        st.caption(_t("changes_rs_awaiting_second_run", lang))
        return
    changes = rising_stars_engine.rising_stars_changes()
    new, dropped = changes["new"], changes["dropped"]
    if not new and not dropped:
        st.caption(_t("changes_none", lang))
        return
    if show_heading:
        st.markdown(f"**{_t('changes_heading', lang)}**")
    rows = []
    if new:
        chips = "".join(_changes_chip_html(d["ticker"], "new") for d in new)
        rows.append((_t("changes_strip_new_label", lang, n=len(new)), "new", chips))
    if dropped:
        chips = "".join(_changes_chip_html(d["ticker"], "drop") for d in dropped)
        rows.append((_t("changes_strip_dropped_label", lang, n=len(dropped)), "drop", chips))
    rows_html = "".join(
        _changes_row_html(label, variant, chips, is_last=(i == len(rows) - 1))
        for i, (label, variant, chips) in enumerate(rows)
    )
    st.markdown(
        "<div style='background:#0e1930;border:1px solid #1f3352;border-radius:12px;"
        "padding:16px 20px;margin-bottom:8px;'>" + rows_html + "</div>",
        unsafe_allow_html=True,
    )


_CHANGES_BOX_OPTIONS = ("top200", "qos", "rs")


def _changes_box_option_label(option, lang):
    """TASK 99c: the exact visible text for one changes-box radio
    option/title suffix - "Top 200" (a new, dedicated i18n key - no
    existing tab is literally labeled that) for "top200", and the
    SAME label real tab buttons already use (top100.tab_quality_on_
    sale/top100.tab_rising_stars) for "qos"/"rs", so this box's own
    wording can never drift from what those tabs actually say."""
    if option == "qos":
        return _t("tab_quality_on_sale", lang)
    if option == "rs":
        return _t("tab_rising_stars", lang)
    return _t("changes_option_top200", lang)


def _render_changes_box_selector(enriched, lang, show_rising_stars, show_qos):
    """TASK 99c (Director/owner-directed, 12 Dec 2026) - replaces TASK
    99/99b's tab-following mechanism ENTIRELY: the label-matching
    script, the per-tab hidden st.container() boxes (country/market
    included), the show/hide <style> block, _changes_box_plan()/
    _changes_box_script() and the country-tab membership machinery -
    all removed (TASK 99/99b never actually worked on desktop or
    mobile, per the owner's own 12 Dec report, and left an empty gap
    under the box even when it didn't). st.tabs() itself was never
    touched by any of that and stays untouched here too.

    In its place: ONE box, in the exact same position above the tabs,
    holding a horizontal st.radio selector - "Top 200" (default) /
    "Quality on sale" / "Rising Stars" - that picks which content
    shows INSIDE this same box. No hidden elements, no injected
    script, nothing that can leave a stray gap. The selected option
    persists across reruns via st.radio's own `key=` (backed by st.
    session_state, per the task's own explicit ask - no separate
    session-state plumbing needed).

    "Rising Stars" is offered as an option ONLY when that TAB itself
    is visible this render (`show_rising_stars` - the exact same gate
    render_top100_page() uses for the tab itself), so a viewer who
    can't see that tab is never offered a changes view for data they
    have no other way to see. "Quality on sale" (TASK 99c fix, Director
    review) has the SAME treatment via `show_qos` - the exact same
    `_show_quality_on_sale_tab` gate (_quality_on_sale_live() or
    owner) render_top100_page() uses for THAT tab - not the earlier,
    always-on draft: offering a changes view for a tab a viewer can't
    see is the exact gap this gate exists to close for Rising Stars
    too, so Quality on sale gets no special exemption from it."""
    options = ["top200"]
    if show_qos:
        options.append("qos")
    if show_rising_stars:
        options.append("rs")
    key = "sdd_chg_selected_option"
    if st.session_state.get(key) not in options:
        st.session_state[key] = "top200"
    with st.container(key="sdd_chg_box"):
        selected = st.radio(
            "changes_box_selector", options,
            format_func=lambda o: _changes_box_option_label(o, lang),
            horizontal=True, label_visibility="collapsed", key=key,
        )
        st.markdown(f"**{_t('changes_heading', lang)} · {_changes_box_option_label(selected, lang)}**")
        try:
            if selected == "top200":
                if _changes_rule_changed(enriched):
                    st.caption(_t("changes_strip_rule_changed", lang))
                else:
                    new, dropped, awaiting_chips, not_rated_chips = _changes_strip_data(enriched, lang)
                    _render_changes_rows_box(new, dropped, awaiting_chips, not_rated_chips,
                                              lang, show_heading=False)
            elif selected == "qos":
                _render_qos_changes_box(lang, show_heading=False)
            else:
                _render_rising_stars_changes_box(lang, show_heading=False)
        except Exception as e:
            print(f"[changes_box] {selected} option render failed (non-fatal): {e}")
            st.caption(_t("changes_none", lang))


_RISING_STARS_GATE_LABEL_KEYS = {
    "revenue_growth": "rising_stars_gate_revenue_growth",
    "gross_margin": "rising_stars_gate_gross_margin",
    "owner_earnings_before_growth": "rising_stars_gate_owner_earnings",
    # TASK 90b (3 Dec 2026): Gate 3b, "capex scaling" - runs right after
    # gate 3 in rising_stars_engine.GATE_FUNCTIONS, so gate_order (built
    # from that list) already places it here with no change needed.
    "capex_scaling": "rising_stars_gate_capex_scaling",
    "operating_margin_improvement": "rising_stars_gate_op_margin",
    "cash_runway": "rising_stars_gate_cash_runway",
    "dilution": "rising_stars_gate_dilution",
    "no_data": "rising_stars_gate_no_data",
}


def _rising_stars_runway_text(runway_gate_value, lang):
    """"FCF+" when the gate's own value shows FCF>=0 (runway_years is
    None in that case - never a fabricated year count for a company
    that isn't burning cash at all), "<n>y" otherwise, blank when the
    gate had no data at all."""
    if not runway_gate_value:
        return ""
    if runway_gate_value.get("runway_years") is None:
        return _t("rising_stars_runway_fcf_plus", lang)
    return f"{runway_gate_value['runway_years']:.1f}y"


def _rising_stars_op_margin_text(om_gate_value):
    """"8.0% vs 5.0%" - one column, two numbers, per the task's own
    "Op margin now vs 2y ago" column spec. Blank when the gate had no
    data (never half a comparison)."""
    if not om_gate_value:
        return ""
    return f"{om_gate_value['operating_margin_now'] * 100:.1f}% vs {om_gate_value['operating_margin_past'] * 100:.1f}%"


def _rising_stars_research_score(ticker):
    """TASK 98 (10 Dec 2026): a Rising Stars ticker's own Research
    Score, looked up DIRECTLY by ticker - top100_store.latest_score_
    for_ticker() + top100_engine.composite_score(), the same pair of
    calls fundamentals_data._log_eps_diag()-style diagnostics and
    top100_engine's own admin panels already use for an arbitrary
    ticker. Replaces the old `enriched`-pool-only lookup (pool_row.get(
    "composite")), which only ever worked for a Rising Stars ticker
    that ALSO happened to be in tonight's Top 200 pool - most Rising
    Stars entrants (smaller/emerging names) are not, so the Research
    Score column was blank for nearly everyone before this fix. None
    (blank, never 0) when this ticker has never been scored at all."""
    score_row = top100_store.latest_score_for_ticker(ticker, top100_engine.MODEL_TOP100)
    if score_row is None:
        return None
    return top100_engine.composite_score(score_row)


def _rising_stars_score_row(ticker):
    """TASK 98c (Director-directed, 12 Dec 2026): a Rising Stars
    ticker's own FULL score_row (with "dims", for the dimension-chip/
    verdict/justification display a RATED card now also shows) - None
    for a ticker never scored, OR one the model explicitly declined to
    rate (score_row["not_rated"]). Rising Stars has only ONE "not shown
    as a rated card yet" reason ("Scoring pending" - the nightly AI
    batch hasn't returned), unlike Top 200's richer not_rated/failed
    split, so both cases are folded into the same None here; the
    caller treats a None result as "waiting for scoring" either way.
    Same top100_store.latest_score_for_ticker() lookup _rising_stars_
    research_score() above already uses - a second call rather than
    sharing one, since most render paths need only one of the two."""
    score_row = top100_store.latest_score_for_ticker(ticker, top100_engine.MODEL_TOP100)
    if score_row is None or score_row.get("not_rated"):
        return None
    return score_row


def rising_stars_recent_badge_map(tickers, lang):
    """TASK 106 (Director-directed, 18 Dec 2026): the same blue
    "Recently added · <date>" badge Top 200/Quality on sale cards show
    (recent_badge_map()/qos_recent_badge_map() above), but driven by
    the Rising Stars list's OWN membership history (rising_stars_
    store.rising_stars_membership_history, TASK 98c) - NEVER Top 200
    pool/streak membership, which is a completely different list a
    ticker can be on, or not on, independently of Rising Stars.

    Same gate (TOP200_RECENT_BADGE_LIVE / owner, via _recent_badge_
    live()/_is_owner_for_refresh() - no new switch) and same window
    (_RECENT_BADGE_WINDOW_DAYS calendar days of today's own Brisbane
    date) as the Top 200 badge - reuses _recent_added_badge_html()
    directly, so the wording/colour/shape is identical, never a
    second Rising-Stars-specific copy.

    FALSE LABEL GUARD (item 4): rising_stars_membership_history only
    started being written with TASK 98c (12 Dec 2026), so a ticker
    whose rising_stars_store.days_in_list_map()-reported date_joined
    equals the OLDEST run_date ever recorded (rising_stars_store.
    membership_history_dates()'s own last, i.e. smallest, entry - its
    own DESC order) has an UNKNOWN true join date: it may simply have
    been on the list since before recording began, same caveat that
    function's own docstring already documents. Such a ticker gets no
    badge at all, even if that oldest date falls inside the recency
    window - otherwise every ticker present on the very first recorded
    night (or, before this table has much history at all, EVERY
    ticker currently on the list) would wrongly show as "new"."""
    if not tickers:
        return {}
    if not (_recent_badge_live() or _is_owner_for_refresh()):
        return {}
    days_map = rising_stars_store.days_in_list_map(list(tickers))
    if not days_map:
        return {}
    all_dates = rising_stars_store.membership_history_dates()
    if not all_dates:
        return {}
    oldest_date = all_dates[-1]
    cutoff = _today_brisbane() - _dt.timedelta(days=_RECENT_BADGE_WINDOW_DAYS - 1)
    out = {}
    for ticker, (_days_in_list, date_joined) in days_map.items():
        if not date_joined or date_joined == oldest_date:
            continue
        try:
            as_of_date = _dt.datetime.strptime(date_joined, "%Y-%m-%d").date()
        except ValueError:
            continue
        if as_of_date >= cutoff:
            out[ticker] = _recent_added_badge_html(date_joined, lang)
    return out


def _incremental_margin_live():
    """INCREMENTAL_MARGIN_LIVE gate (TASK 104, 18 Dec 2026) - same
    shape as _recent_badge_live() above: unset/"0" means owner-only,
    "1" means live for everyone. Shared by BOTH the Deep Dive
    Fundamentals metric (auto_compounder_engine._build_fundamentals()
    reads this same env var itself) and this module's own Rising
    Stars card stat below - one switch, two places."""
    return os.environ.get("INCREMENTAL_MARGIN_LIVE", "0").strip() == "1"


_IOM_COLOR_HEX = {"red": "#fb7185", "amber": "#fbbf24", "green": "#34d399"}


def _rising_stars_iom_stat_html(result, lang):
    """One Incremental Operating Margin stat chip for a Rising Stars
    card, from auto_compounder_engine.incremental_operating_margin()'s
    own result dict - same colours as Deep Dive's band_gauge() (red/
    amber/green text, or grey + trailing '*' + a hover tooltip with
    the note when `result["misleading"]` is True) - never a second,
    independently-derived colour rule."""
    value_text = f"{result['value'] * 100:.0f}%"
    if result.get("misleading"):
        color = "#8aa0b8"
        value_text += "*"
        tooltip = result.get("note") or ""
    else:
        color = _IOM_COLOR_HEX.get(result.get("color"), "#e6edf5")
        tooltip = ""
    label = _t("rising_stars_col_iom", lang)
    tip_attr = f" title='{html.escape(tooltip)}'" if tooltip else ""
    cursor = "help" if tooltip else "default"
    return (
        f"<span{tip_attr} style='cursor:{cursor};'>"
        f"<span style='color:#8aa0b8;'>{html.escape(label)}:</span> "
        f"<span style='color:{color};font-weight:600;'>{html.escape(value_text)}</span></span>"
    )


def rising_stars_incremental_margin_map(tickers, lang):
    """{ticker: html_chip} for every ticker in `tickers` whose
    Incremental Operating Margin can actually be computed - TASK 104
    (Director-directed, 18 Dec 2026). {} (nobody gets a stat) when the
    INCREMENTAL_MARGIN_LIVE gate is closed AND the current viewer
    isn't the owner - same _recent_badge_live()-shaped gate as the
    "Recently added" badge above, reusing _is_owner_for_refresh().

    Reads each ticker's own already-cached fundamentals bundle via
    fundamentals_data.peek_cached_bundle() - a read-only, NO-FETCH
    peek (the same function the Admin Dashboard's own read-only
    multi-ticker tools already use), so this never makes a new Yahoo
    call. The SAME auto_compounder_engine.incremental_operating_
    margin() calculation Deep Dive's Fundamentals metric uses - one
    shared function, no second copy. A ticker with nothing cached yet,
    or whose calculation has no value at all (financials-mode, fewer
    than 3 annual columns, a missing figure, a zero revenue delta), is
    simply absent from the returned map - the card then shows no stat
    for it, same "never show a placeholder for missing data" rule
    every other Rising Stars stat already follows."""
    if not tickers:
        return {}
    if not (_incremental_margin_live() or _is_owner_for_refresh()):
        return {}
    import auto_compounder_engine
    import fundamentals_data
    out = {}
    for ticker in tickers:
        bundle = fundamentals_data.peek_cached_bundle(ticker)
        if bundle is None:
            continue
        result = auto_compounder_engine.incremental_operating_margin(bundle, ticker=ticker)
        if result["value"] is None:
            continue
        out[ticker] = _rising_stars_iom_stat_html(result, lang)
    return out


def _rising_stars_dataframe(saved_rows, enriched, lang):
    """TASK 90f (10 Dec 2026): `saved_rows` is rising_stars_store.
    get_saved_run()["rows"] - the nightly job's OWN already-evaluated
    display rows (rising_stars_engine.build_ranked_rows(), computed
    once at job time). This function only applies per-language text
    formatting (op_margin_text/runway_text, EN/ES) to each row's raw
    gate-value dicts and attaches Price from `enriched` (render_
    top100_page()'s own current_pool()-plus-composite enrichment -
    current_pool()'s OWN raw rows never carry "composite", only
    _enriched_pool() computes it, same source TASK 85/87's own risk-
    reward table already reads) - blank, never 0, for a ticker outside
    tonight's Top 200 pool. No gate evaluation happens here anymore -
    see build_ranked_rows()'s own docstring for why. Research Score
    (TASK 98, 10 Dec 2026) is looked up directly per ticker
    (_rising_stars_research_score()) rather than from `enriched` - see
    that function's own docstring for why the old pool-only lookup
    left it blank for almost every Rising Stars entrant."""
    pool_by_ticker = {r["ticker"]: r for r in enriched}
    rows = []
    for row in saved_rows:
        pool_row = pool_by_ticker.get(row["ticker"]) or {}
        rows.append({
            "rank": row["rank"],
            "ticker": row["ticker"],
            "company_name": row["company_name"],
            "score": row["score"],
            "revenue_growth": row["revenue_growth"],
            "gross_margin": row["gross_margin"],
            "owner_earnings": row["owner_earnings"],
            "op_margin_text": _rising_stars_op_margin_text(row.get("op_margin_value")),
            "runway_text": _rising_stars_runway_text(row.get("runway_value"), lang),
            "dilution_pct": row["dilution_pct"],
            "research_score": _rising_stars_research_score(row["ticker"]),
            "price": pool_row.get("price"),
        })
    return pd.DataFrame(rows, columns=[
        "rank", "ticker", "company_name", "score", "revenue_growth", "gross_margin",
        "owner_earnings", "op_margin_text", "runway_text", "dilution_pct", "research_score", "price",
    ])


def _rising_stars_stat_html(label, value):
    """One small label/value pair for a Rising Stars card's own stat
    row - blank (renders nothing) when `value` is empty/None, same
    "never show a placeholder for missing data" rule the rest of this
    module's cards already follow."""
    if value in (None, ""):
        return ""
    return (
        f"<span style='color:#8aa0b8;'>{html.escape(label)}:</span> "
        f"<span style='color:#e6edf5;font-weight:600;'>{html.escape(str(value))}</span>"
    )


def _rising_stars_card_html(row, lang):
    """TASK 98 item 2 (Director-directed, 10 Dec 2026): one Rising
    Stars card - ticker, name, Rising Stars score, research score, and
    the key gate values, in the same dark-card visual language the
    Top 200 shelf/rated cards already use (border/background/text
    colours match _render_row()/_shelf_row_html()).

    TASK 98c (Director-directed, 12 Dec 2026): when `row["score_row"]`
    is present (a RATED entrant - see _rising_stars_score_row()'s own
    docstring), this card ALSO reuses the exact same dimension-chip
    grid and verdict lines (_score_chip_html()/_inversion_line_html()/
    _competitive_landscape_html()/_headwind_line_html()) a Top 200
    rated card shows for the SAME ticker - the task's own "the SAME
    Top 200 card component/content" instruction, reusing those four
    functions directly rather than re-deriving the verdict logic a
    second time (each already takes only `score_row`/`lang`, with no
    dependency on Top-200-only fields like value_score/mos/sector a
    Rising Stars row never has). `row["score_row"]` absent/None (every
    pre-TASK-98c caller, and a WAITING entrant) renders exactly as
    before this task - purely additive."""
    ticker = row["ticker"]
    company_name = row.get("company_name") or ""
    research_score = row.get("research_score")
    score_row = row.get("score_row")
    # TASK 98c (12 Dec 2026): `row` normally comes straight from
    # _rising_stars_dataframe()'s own pandas DataFrame
    # (_render_rising_stars_cards()'s own df.to_dict("records")) - a
    # None value in any of these numeric columns is silently coerced
    # to a real float NaN by pandas at DataFrame-construction time
    # (the exact root cause of the live "Research Score: nan" bug -
    # NaN is not None, so a plain "is not None" guard lets it through
    # to an f-string, which renders the literal text "nan"). pd.isna()
    # catches both None and NaN uniformly - every "missing" check in
    # this card now goes through it.
    _missing = pd.isna
    research_score_html = (
        f"<span style='background:#1b2e4a;color:#7fd0ff;border-radius:6px;padding:2px 8px;"
        f"font-weight:700;font-size:12px;'>{_t('col_research_score', lang)}: {research_score:.1f}</span>"
        if not _missing(research_score) else
        f"<span style='color:#5b6b85;font-size:12px;'>{_t('col_research_score', lang)}: -</span>"
    )
    stats = " &nbsp;·&nbsp; ".join(filter(None, [
        _rising_stars_stat_html(
            _t("rising_stars_col_revenue_growth", lang),
            f"{row['revenue_growth']:.0f}%" if not _missing(row.get("revenue_growth")) else None,
        ),
        _rising_stars_stat_html(
            _t("rising_stars_col_gross_margin", lang),
            f"{row['gross_margin']:.0f}%" if not _missing(row.get("gross_margin")) else None,
        ),
        _rising_stars_stat_html(_t("rising_stars_col_op_margin", lang), row.get("op_margin_text")),
        _rising_stars_stat_html(_t("rising_stars_col_runway", lang), row.get("runway_text")),
        # TASK 104 (18 Dec 2026): Incremental Operating Margin - already
        # a complete, pre-coloured/tooltipped HTML chip (built once per
        # page by rising_stars_incremental_margin_map(), not a plain
        # label/value pair), so it's inserted directly rather than
        # through _rising_stars_stat_html().
        row.get("iom_html"),
        _rising_stars_stat_html(
            _t("rising_stars_col_dilution", lang),
            f"{row['dilution_pct']:+.1f}%" if not _missing(row.get("dilution_pct")) else None,
        ),
    ]))
    # TASK 98c: the SAME dimension-chip grid + verdict lines a Top 200
    # rated card shows, reused directly - see this function's own
    # docstring above. "" (no change at all to the card) whenever
    # score_row is absent/None.
    dims_html = (
        "<div style='margin-top:6px;'>"
        + "".join(
            _score_chip_html(key, (score_row["dims"].get(key) or {}).get("score"),
                              score_row["dims"].get(key), lang)
            for key in top100_engine.DIMENSION_KEYS
        )
        + "</div>"
        + _inversion_line_html(score_row, lang)
        + _competitive_landscape_html(score_row, lang)
        + _headwind_line_html(score_row, lang)
    ) if score_row is not None else ""
    # TASK 106 (18 Dec 2026): the "Recently added" badge, beside the
    # name - same display:flex;flex-wrap:wrap pattern _render_row()'s
    # own header_bits container uses for the Top 200 card's badges,
    # so it wraps under the name on a phone instead of overflowing.
    recent_badge_html = row.get("recent_badge_html") or ""
    return (
        "<div style='border:1px solid #2a3f63;border-radius:10px;padding:10px 14px;"
        "margin-bottom:8px;background:#111b2e;'>"
        "<div style='display:flex;justify-content:space-between;align-items:center;'>"
        "<div style='display:flex;flex-wrap:wrap;align-items:center;gap:6px;'>"
        f"<b style='color:#e6edf5;font-size:15px;'>{html.escape(ticker)}</b>"
        f"<span style='color:#8aa0b8;font-size:12.5px;'>{html.escape(company_name)}</span>"
        + recent_badge_html +
        "</div>"
        "<div style='display:flex;gap:8px;align-items:center;'>"
        f"<span style='background:#17331f;color:#6fe0a0;border-radius:6px;padding:2px 8px;"
        f"font-weight:700;font-size:12px;'>{_t('rising_stars_score_col', lang)}: {row['score']:.1f}</span>"
        f"{research_score_html}"
        "</div></div>"
        f"<div style='margin-top:6px;font-size:12.5px;'>{stats}</div>"
        + dims_html
        # TASK 108B (Director-directed): the card box, below the
        # headwind on a rated card (inside dims_html above) OR right
        # after the stats line on a waiting card (dims_html == "") -
        # "the box never disappears" rule, independent of score_row.
        + temp_setback_render.card_box_html(ticker, lang)
        + estimate_revision_render.forecast_line_html(ticker, lang) +
        "</div>"
    )


def _rising_stars_waiting_row_html(detail, lang):
    """TASK 98c (Director-directed, 12 Dec 2026): one row of the Rising
    Stars "not yet scored" section - same visual shape (colours,
    layout, ticker link) as the Top 200 page's own _not_rated_row_html()
    (see that function's own docstring), plus days-in-list (Rising
    Stars' own membership-history concept - rising_stars_store.
    days_in_list_map() - which the Top 200 not-rated row has no
    equivalent of, so this is its own small renderer rather than
    reusing that function directly). Reason is always "Scoring
    pending" - Rising Stars has just the one cause, unlike Top 200's
    richer not_rated/failed split."""
    date_text = (detail.get("date_joined") or "")[:10]
    days_in_list = detail.get("days_in_list")
    days_text = _t("rising_stars_days_in_list", lang, days=days_in_list) if days_in_list is not None else ""
    return (
        "<div style='display:flex;gap:10px;align-items:baseline;font-size:12.5px;"
        "padding:4px 0;color:#8aa0b8;flex-wrap:wrap;'>"
        f"<a href='/deep-dive?ticker={html.escape(detail['ticker'])}' target='_self' "
        "style='color:#2dd4bf;font-weight:800;font-size:13px;text-decoration:none;'>"
        f"{html.escape(detail['ticker'])}</a>"
        f"<span>{html.escape(detail['company_name'] or detail['ticker'])}</span>"
        + (detail.get("recent_badge_html") or "") +
        f"<span style='color:#5b7290;'>{html.escape(detail['market'])}</span>"
        + (f"<span style='color:#5b7290;'>{html.escape(date_text)}</span>" if date_text else "")
        + (f"<span style='color:#5b7290;'>{html.escape(days_text)}</span>" if days_text else "")
        + f"<span style='color:#5b7290;font-size:11px;'>{html.escape(_t('rising_stars_scoring_pending', lang))}</span>"
        "</div>"
        # TASK 108B (Director-directed): the card box, as its own
        # sibling block - same "never disappears" rule as every other
        # Top 200 row/card.
        + temp_setback_render.card_box_html(detail["ticker"], lang)
        + estimate_revision_render.forecast_line_html(detail["ticker"], lang)
    )


def _render_rising_stars_waiting_section(waiting_rows, lang, badge_map=None):
    """TASK 98c (12 Dec 2026): the collapsed "not yet scored" section
    underneath the rated cards - same st.expander/collapsed-by-default
    pattern as _render_not_rated_section() (Top 200's own equivalent),
    reused for its VISUAL/LABEL CONVENTION, not called directly: that
    function's own data model (score_failures_for_model(), degenerate-
    response handling, a model/failed 2-way split) is Top 200-specific
    and doesn't apply here - Rising Stars has just the one reason,
    "Scoring pending" (the nightly AI batch hasn't returned for this
    entrant yet). Shows nothing at all when every entrant is rated.

    `badge_map` (TASK 106, 18 Dec 2026): the caller's own already-
    computed rising_stars_recent_badge_map() result ({} if None) -
    loaded ONCE per page by _render_rising_stars_cards(), never
    recomputed here per row/card."""
    if not waiting_rows:
        return
    badge_map = badge_map or {}
    days_map = rising_stars_store.days_in_list_map([r["ticker"] for r in waiting_rows])
    details = []
    for row in waiting_rows:
        days_in_list, date_joined = days_map.get(row["ticker"], (None, None))
        details.append({
            "ticker": row["ticker"], "company_name": row.get("company_name"),
            "market": peer_context.market_for(row["ticker"]),
            "days_in_list": days_in_list, "date_joined": date_joined,
            "recent_badge_html": badge_map.get(row["ticker"]),
        })
    with st.expander(_t("rising_stars_not_yet_scored_heading", lang), expanded=False):
        st.caption(_t("rising_stars_not_yet_scored_caption", lang))
        st.markdown(
            "".join(_rising_stars_waiting_row_html(d, lang) for d in sorted(details, key=lambda d: d["ticker"])),
            unsafe_allow_html=True,
        )


def _render_rising_stars_cards(df, lang):
    """Renders every row of `df` (_rising_stars_dataframe()'s own
    output, already sorted by score descending, capped at 20 by
    rising_stars_engine.ranked_rising_stars() itself) as a card - no
    size limit beyond that existing cap (the task's own "large
    companies like MU stay" instruction: this never filters by market
    cap or any other size signal, only by Rising Stars rank).

    TASK 98c (Director-directed, 12 Dec 2026): now splits into RATED
    (a real score_row exists - _rising_stars_score_row()) and WAITING
    groups. RATED entrants render first, in the SAME rank order the
    table already shows, each as the full Top 200-style card
    (_rising_stars_card_html()'s own dims_html block) plus the SAME
    "why here" tap-expand justification panel a Top 200 rated row
    shows (_render_row()'s own expander block, reused verbatim here -
    both read the identical score_row["dims"] shape). WAITING entrants
    (never scored, or the model explicitly declined) render underneath
    in a collapsed section instead - see _render_rising_stars_waiting_
    section()'s own docstring."""
    # TASK 106 (18 Dec 2026): loaded ONCE per page, for every ticker in
    # `df` (rated AND waiting together) - never recomputed per card.
    badge_map = rising_stars_recent_badge_map(df["ticker"].tolist(), lang)
    # TASK 104 (18 Dec 2026): same "load once per page" convention -
    # Incremental Operating Margin is shown only on rated cards (the
    # same stat row Op margin/Runway/Dilution already live on; waiting
    # rows have no such stats at all today), so this is only looked up
    # for rated entrants below, not the whole page's tickers.
    rated, waiting = [], []
    for row in df.to_dict("records"):
        score_row = _rising_stars_score_row(row["ticker"])
        if score_row is not None:
            rated.append(dict(row, score_row=score_row, recent_badge_html=badge_map.get(row["ticker"])))
        else:
            waiting.append(row)
    if rated:
        iom_map = rising_stars_incremental_margin_map([r["ticker"] for r in rated], lang)
        for row in rated:
            row["iom_html"] = iom_map.get(row["ticker"])
    for row in rated:
        st.markdown(_rising_stars_card_html(row, lang), unsafe_allow_html=True)
        score_row = row["score_row"]
        with st.expander(f"{row['ticker']} — {_t('why_here_label', lang)}", expanded=False):
            for key in top100_engine.DIMENSION_KEYS:
                dim = score_row["dims"].get(key) or {}
                if dim.get("score") is None and not dim.get("justification"):
                    continue
                score_text = str(dim["score"]) if dim.get("score") is not None else "—"
                period = f" ({dim['source_period']})" if dim.get("source_period") else ""
                st.markdown(
                    f"**{html.escape(_t(f'dim_{key}', lang))} — {html.escape(score_text)}**"
                    f"{html.escape(period)}  \n{html.escape(dim.get('justification') or '')}"
                )
    _render_rising_stars_waiting_section(waiting, lang, badge_map)


def _rising_stars_export_row(rank, row):
    """One row of the Rising Stars Excel export - the SAME columns the
    on-screen table shows (per the task's own item 3 spec: "the
    table's columns + research score + every gate value" - research
    score and every one of the 6 gate values are already present as
    their own table column, so this is a direct 1:1 mapping, English
    labels, no reshaping).

    TASK 98c (12 Dec 2026): "Research Score" is explicitly NaN-guarded
    - `row.get("research_score")`, read back from _rising_stars_
    dataframe()'s own pandas DataFrame, is a real float NaN (not None)
    for a waiting entrant whose underlying value was None (pandas'
    own None-in-a-numeric-column coercion) - writing that raw NaN into
    the workbook would show a literal "nan"/NaN cell instead of a
    blank one."""
    research_score = row.get("research_score")
    return {
        "Rank": rank,
        "Ticker": row["ticker"],
        "Company": row.get("company_name"),
        "Rising Stars Score": row.get("score"),
        "Revenue Growth %": row.get("revenue_growth"),
        "Gross Margin %": row.get("gross_margin"),
        "Owner Earnings": row.get("owner_earnings"),
        "Op Margin (now vs 2y ago)": row.get("op_margin_text"),
        "Cash Runway": row.get("runway_text"),
        "Dilution %/yr": row.get("dilution_pct"),
        "Research Score": research_score if pd.notna(research_score) else None,
        "Price": row.get("price"),
    }


_RISING_STARS_EXPORT_COLUMNS = [
    "Rank", "Ticker", "Company", "Rising Stars Score", "Revenue Growth %",
    "Gross Margin %", "Owner Earnings", "Op Margin (now vs 2y ago)",
    "Cash Runway", "Dilution %/yr", "Research Score", "Price",
]


def _render_rising_stars_export_button(df, lang):
    """TASK 98 item 3 (10 Dec 2026): the owner-only "⬇ Download
    (Excel)" pill for the Rising Stars tab - same button HTML/style/
    placement as _render_top200_export_button() (copied rather than
    called directly: that function's own signature is tightly coupled
    to Top 200's quality_moat_map/top200_rank_map/qos_rank_map/
    streak_start_map params, none of which apply here), reusing data_
    export_engine.build_top200_tab_workbook() itself via its new
    `columns`/`sheet_title` params (TASK 98) rather than a second
    workbook-building function. Row count always equals len(df) - the
    exact list the table/cards above show, never re-queried."""
    if not _is_owner_for_refresh() or df.empty:
        return
    rows = [_rising_stars_export_row(i, row) for i, row in enumerate(df.to_dict("records"), start=1)]
    xlsx_bytes = data_export_engine.build_top200_tab_workbook(
        rows, columns=_RISING_STARS_EXPORT_COLUMNS, sheet_title="Rising Stars",
    )
    b64 = base64.b64encode(xlsx_bytes).decode("ascii")
    file_name = data_export_engine.top200_export_filename("rising_stars")
    label = html.escape(_t("export_button", lang))
    st.markdown(
        "<div style='display:flex;justify-content:flex-end;margin-bottom:8px;'>"
        "<a href='data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;"
        f"base64,{b64}' download='{html.escape(file_name)}' "
        "style='display:inline-flex;align-items:center;gap:5px;border-radius:999px;"
        "padding:4px 14px;font-size:11.5px;font-weight:700;background:transparent;"
        "border:1px solid #2a3f63;color:#8aa0b8;text-decoration:none;cursor:pointer;'>"
        f"⬇ {label}</a></div>",
        unsafe_allow_html=True,
    )


def _rising_stars_column_config(lang):
    return {
        "rank": st.column_config.NumberColumn(_t("risk_reward_col_rank", lang), format="%d"),
        "ticker": st.column_config.TextColumn(_t("col_ticker", lang)),
        "company_name": st.column_config.TextColumn(_t("col_company", lang)),
        "score": st.column_config.NumberColumn(_t("rising_stars_score_col", lang), format="%.1f"),
        "revenue_growth": st.column_config.NumberColumn(_t("rising_stars_col_revenue_growth", lang), format="%.0f%%"),
        "gross_margin": st.column_config.NumberColumn(_t("rising_stars_col_gross_margin", lang), format="%.0f%%"),
        "owner_earnings": st.column_config.NumberColumn(_t("rising_stars_col_owner_earnings", lang), format="%.1f"),
        "op_margin_text": st.column_config.TextColumn(_t("rising_stars_col_op_margin", lang)),
        "runway_text": st.column_config.TextColumn(_t("rising_stars_col_runway", lang)),
        "dilution_pct": st.column_config.NumberColumn(_t("rising_stars_col_dilution", lang), format="%+.1f%%"),
        "research_score": st.column_config.NumberColumn(_t("col_research_score", lang), format="%.1f"),
        "price": st.column_config.NumberColumn(_t("col_price", lang), format="%.2f"),
    }


def _rising_stars_near_miss_detail(failed_gate, value, lang):
    """TASK 90d (4 Dec 2026, item 3) - the near-miss list's own failing
    VALUE, e.g. "(18.2%/yr)" for a dilution below_threshold or "(no
    data: OCF)" for a missing-input no_data - blank for any gate/
    reason shape this doesn't specifically know how to format (the
    ticker + gate name alone still shows, same as before this task)."""
    if not value:
        return ""
    if "dilution_cagr" in value:
        return f" ({value['dilution_cagr'] * 100:+.1f}%/yr)"
    if "missing" in value:
        return f" ({html.escape(_t('rising_stars_no_data_label', lang))}: {html.escape(str(value['missing']))})"
    return ""


def _rising_stars_funnel_html(funnel, no_data_by_gate, near_misses, awaiting_count, lang):
    gate_order = [name for name, _ in rising_stars_engine.GATE_FUNCTIONS]
    rows_html = "".join(
        "<tr>"
        f"<td style='padding:4px 10px;'>{html.escape(_t(_RISING_STARS_GATE_LABEL_KEYS[name], lang))}</td>"
        f"<td style='padding:4px 10px;text-align:right;font-weight:700;'>{funnel.get(name, 0)}</td>"
        "</tr>"
        for name in gate_order
    )
    # TASK 90d (4 Dec 2026, item 4): "No data" broken down by gate
    # (instead of one combined total) - only gates that actually had a
    # no_data reason fire at least once are shown, so a clean run's
    # funnel doesn't carry a wall of zero rows.
    no_data_rows_html = "".join(
        "<tr>"
        f"<td style='padding:4px 10px;color:#aebfd4;'>{html.escape(_t(_RISING_STARS_GATE_LABEL_KEYS[name], lang))}</td>"
        f"<td style='padding:4px 10px;text-align:right;'>{no_data_by_gate.get(name, 0)}</td>"
        "</tr>"
        for name in gate_order if no_data_by_gate.get(name, 0) > 0
    )
    near_miss_html = "".join(
        f"<li>{html.escape(nm['ticker'])} — {html.escape(_t(_RISING_STARS_GATE_LABEL_KEYS[nm['failed_gate']], lang))}"
        f"{_rising_stars_near_miss_detail(nm['failed_gate'], nm.get('value'), lang)}</li>"
        for nm in near_misses
    )
    return (
        "<table style='width:100%;border-collapse:collapse;font-size:12.5px;color:#e6edf5;margin-bottom:12px;'>"
        "<thead><tr>"
        f"<th style='text-align:left;padding:4px 10px;color:#7f95b3;'>{html.escape(_t('rising_stars_funnel_heading', lang))}</th>"
        f"<th style='text-align:right;padding:4px 10px;color:#7f95b3;'>#</th>"
        "</tr></thead>"
        f"<tbody>{rows_html}</tbody>"
        "</table>"
        f"<div style='font-weight:700;margin-bottom:4px;'>{html.escape(_t('rising_stars_no_data_heading', lang))}</div>"
        + (
            "<table style='width:100%;border-collapse:collapse;font-size:12.5px;color:#e6edf5;margin-bottom:8px;'>"
            f"<tbody>{no_data_rows_html}</tbody></table>"
            if no_data_rows_html else
            f"<div style='color:#5b7290;margin-bottom:8px;'>{html.escape(_t('rising_stars_no_no_data', lang))}</div>"
        )
        + f"<div style='color:#5b7290;margin-bottom:12px;'>{html.escape(_t('rising_stars_awaiting_cap', lang, n=awaiting_count))}</div>"
        + f"<div style='font-weight:700;margin-bottom:4px;'>{html.escape(_t('rising_stars_near_misses_heading', lang))}</div>"
        + (f"<ul>{near_miss_html}</ul>" if near_misses else
           f"<div style='color:#5b7290;'>{html.escape(_t('rising_stars_no_near_misses', lang))}</div>")
    )


def _render_rising_stars_tab(enriched, lang):
    """TASK 90 addition 2b (Director-directed, owner-approved 3 Dec
    2026, safety addition): the WHOLE tab body (_render_rising_stars_
    tab_inner() below) runs inside this try/except - any exception
    anywhere in it (a bad stored row, a gate/scoring bug, anything)
    is caught and logged here, and this tab alone falls back to the
    "temporarily unavailable" caption. Every OTHER Top 200 tab is
    rendered by its own separate call in render_top100_page()'s own
    tab loop, so a failure here can never affect them - this wrapper
    is an extra guarantee of that, not the only reason it's true."""
    try:
        _render_rising_stars_tab_inner(enriched, lang)
    except Exception as e:
        print(f"[rising_stars] tab render failed (non-fatal): {e}")
        st.caption(_t("rising_stars_unavailable", lang))


def _render_rising_stars_tab_inner(enriched, lang):
    """TASK 90 (Director-directed, owner-approved 3 Dec 2026) - "Top
    20 Rising Stars": fast-growing companies with real unit economics
    whose current FCF/profit is depressed by growth spending. Reads
    ONLY data nightly_scan.py's own rising_stars_snapshot/rising_
    stars_income_cache already hold (rising_stars_engine.ranked_
    rising_stars()'s own pure-function ranking over them) - no live
    computation, no network call, no Claude API call, zero effect on
    Value Score/Research Score/Top 200 or Quality on sale selection.
    `enriched` (render_top100_page()'s own current_pool()-plus-
    composite enrichment, same contract as _render_risk_reward_tab())
    is used ONLY to look up Research Score/Price for the ranked
    table's own display columns - never fed into a gate or the score.
    Owner-only until rising_stars_engine.top200_rising_stars_live()
    is on (render_top100_page()'s own _show_rising_stars_tab gate,
    same shape as every other preview tab on this page). Before the
    very first nightly run has ever populated a snapshot, shows the
    task's own plain "Building" caption instead of an empty table.

    TASK 90f (10 Dec 2026, FIX): reads rising_stars_store.get_saved_
    run() - the nightly job's own already-computed result - instead
    of ever recomputing ranked_rising_stars()/evaluate_gates() live
    here. That live recompute is what broke after TASK 97's
    BUNDLE_VERSION bump: gate_dilution()'s TASK 90e fallback depended
    on fundamentals_data.peek_cached_bundle(), a disk cache the bump
    silently invalidated for every ticker at once, so every candidate
    failed dilution "no_data" on every page view even though that
    night's 00:30 UTC job itself had already passed 17. Rendering a
    FROZEN saved result removes that live dependency entirely, and
    the job itself no longer depends on peek_cached_bundle() either
    going forward - see rising_stars_engine.extract_balance_sheet_
    shares_annual()'s own docstring.

    TASK 98 (Director-directed, 10 Dec 2026): the top 20 now ALSO
    render as cards (_render_rising_stars_cards(), reusing _rising_
    stars_dataframe()'s own already-computed research score and gate
    values - no separate data-building path) above the unchanged
    sortable table, plus the same owner-only Excel download every
    other Top 200 tab already has (_render_rising_stars_export_
    button()). No size limit on which companies get a card - a large
    company (e.g. MU) stays. Top 200 selection, Value Score, its AI
    batch, and the Rising Stars gates/scoring themselves are
    completely untouched by this task.

    Called only through _render_rising_stars_tab()'s own try/except
    wrapper just above - never directly from render_top100_page()."""
    saved = rising_stars_store.get_saved_run()
    st.caption(_t("rising_stars_caption", lang))
    if not saved or not saved.get("rows"):
        st.caption(_t("rising_stars_building", lang))
        return

    st.caption(_t("rising_stars_run_date", lang, date=saved["run_night"]))
    df = _rising_stars_dataframe(saved["rows"], enriched, lang)
    # TASK 98 items 2/3 (10 Dec 2026): cards (reusing the research-
    # score/gate-value data the table below already computes, no
    # size limit - a large company like MU stays) plus the same
    # owner-only Excel download every other Top 200 tab already
    # offers, same button style/placement. The sortable table stays
    # exactly as it was, right below the cards.
    _render_rising_stars_export_button(df, lang)
    _render_rising_stars_cards(df, lang)
    st.dataframe(
        df, column_config=_rising_stars_column_config(lang),
        hide_index=True, height=38 * min(len(df) + 1, 21),
    )

    if _is_owner_for_refresh():
        # TASK 90d (4 Dec 2026, item 4): how many prefilter-eligible
        # candidates have NEVER been income-cached at all (the nightly
        # fetch cap simply hasn't reached them yet) - shown as its own
        # "awaiting statements (cap)" line so a genuine data gap (a
        # ticker that WAS fetched but still came back no_data on some
        # gate) is never mixed in with "just not fetched yet".
        try:
            _eligible = rising_stars_engine.prefilter_survivors(log=lambda *a, **k: None)
            _cached_tickers = set(rising_stars_store.all_income_cache().keys())
            awaiting_count = sum(1 for t in _eligible if t not in _cached_tickers)
        except Exception:
            awaiting_count = 0
        with st.expander(_t("rising_stars_funnel_expander", lang), expanded=False):
            st.markdown(
                _rising_stars_funnel_html(
                    saved["funnel"], saved["no_data_by_gate"], saved["near_misses"],
                    awaiting_count, lang,
                ),
                unsafe_allow_html=True,
            )


def _is_owner_for_refresh():
    """Deferred, FAIL-CLOSED owner check for the Refresh all control -
    same shape as compounder_ui.py's own Trading Cost diagnostics gate
    (deferred ai_gate/paywall_engine import, since this module has no
    top-level dependency on either) and page_admin_dashboard()'s own
    independent ai_gate.is_owner() check. ANY exception here (import
    failure, no signed-in email, anything) resolves to "not owner" -
    never the other way around."""
    try:
        import ai_gate
        import paywall_engine
        return bool(ai_gate.is_owner(paywall_engine.current_user_email()))
    except Exception:
        return False


# -----------------------------------------------------------------
# TASK 50 (Director-directed, 12 Nov 2026) - owner-only "Download
# (Excel)" export, one per Top 200 tab. Every row/column value here is
# ALREADY on the page for a rated card (score_row's own v3/v5 fields,
# support_levels_store.get()/drop_chip_store.get() - the same two
# stores _support_chip_html()/_drop_chip_html() already read per card,
# _tradability_spread_pct(), top100_store.current_streak_start_dates())
# except Quality (v1)/Quality v2/Moat, which this page has never shown
# anywhere before - see top100_engine.quality_moat_by_ticker()'s own
# docstring for why that one extra (still network/scoring-free) lookup
# is needed and why it's safe to pay only for the owner.
#
# A ROW SELECTION FUNCTION PER TAB, mirroring that tab's own render
# function's selection logic (sort/gate/filter/cap) via the SAME
# shared primitives (_sort_and_gate_rated()/_ranked_rows_after_
# filters()) rather than sharing the render function itself - kept
# deliberately separate from (not spliced into) the existing render_*
# functions, so this read-only addition can never change what an
# ordinary visitor's page render does, per this repo's own "prefer
# additive changes... especially on read paths real visitors hit right
# now" rule. "Paginated tabs: ALL rows" (the Quality on sale tab's own
# Show-all toggle) is satisfied by iterating the FULL candidate list
# here, never the page-size-limited slice the render function itself
# displays by default.
# -----------------------------------------------------------------


def _top20_tab_export_rows(enriched, sort_mode, currency=None, filters=None,
                            exclude_tickers=None, only_tickers=None):
    """Same selection _render_top20_tab() itself applies (sort/gate,
    currency filter, exclude/only tickers, the 20-row cap, then the
    filter bar) - used for Mixed/USA/Foreign US-listed."""
    rows = _sort_and_gate_rated(enriched, sort_mode)
    if currency:
        rows = [r for r in rows if r["currency"] == currency]
    if exclude_tickers is not None:
        rows = [r for r in rows if r["ticker"] not in exclude_tickers]
    if only_tickers is not None:
        rows = [r for r in rows if r["ticker"] in only_tickers]
    rows = rows[:20]
    return _ranked_rows_after_filters(rows, filters)


def _market_tab_export_rows(market_rows, sort_mode, filters=None):
    """Same selection _render_top20_market_tab() itself applies."""
    rows = _sort_and_gate_rated(market_rows, sort_mode)
    rows = rows[:20]
    return _ranked_rows_after_filters(rows, filters)


def _australia_tab_export_rows(enriched, sort_mode, filters=None):
    """Same selection _render_top20_australia_tab() itself applies -
    the guaranteed-twenty combined pool-AUD + ASX-extension list, never
    capped at 20 (that tab shows every qualifying row, same as here)."""
    pool_au = [r for r in enriched if r["currency"] == "AUD"]
    combined = pool_au + _enriched_asx_extension()
    rows = _sort_and_gate_rated(combined, sort_mode)
    return _ranked_rows_after_filters(rows, filters)


def _full100_tab_export_rows(enriched, sort_mode, filters=None):
    """Same selection _render_full100_tab() itself applies to its own
    RATED list - the bottom "Not rated" shelf is never exported (it has
    none of this export's per-row data: no score_row, no dimensions,
    often no Value Score)."""
    rows = _sort_and_gate_rated(enriched, sort_mode)
    return _ranked_rows_after_filters(rows, filters)


def _candidate_tab_export_rows(candidates, by_ticker):
    """Shared by the "Quality on sale" and "Near the cut-off" export
    buttons - same rank-while-skipping-unrated loop _render_quality_
    on_sale_tab()/_render_near_cutoff_tab() themselves run, over the
    FULL candidate list (never the page-size-limited slice either tab
    displays by default) - "paginated tabs: ALL rows" from the task's
    own spec."""
    ranked = []
    rank = 0
    for cand in candidates:
        row = by_ticker.get(cand["ticker"])
        if not row or not row.get("score_row") or (row["score_row"] or {}).get("not_rated"):
            continue
        rank += 1
        ranked.append((rank, row))
    return ranked


def _top200_export_row(rank, row, *, quality_moat_map, top200_rank_map, qos_rank_map,
                        streak_start_map, gap_to_cutoff=None):
    """One row of the Excel export, in the Director's own exact
    column order (data_export_engine.TOP200_EXPORT_COLUMNS) - English
    values only, same as every other export this site already offers
    (table_to_csv_bytes()/build_deep_dive_workbook() never localize
    their own cell contents either); the page's own lang only picks
    which language the button/column headers show in, not the data.
    `gap_to_cutoff` (float|None): only the "Near the cut-off" tab's own
    caller passes a value - every other tab's export has no such
    column at all (this function's own caller decides whether to use
    it, via `extra_column` on data_export_engine.build_top200_tab_
    workbook())."""
    ticker = row["ticker"]
    score_row = row.get("score_row") or {}
    qm = (quality_moat_map or {}).get(ticker) or {}
    support_entry = support_levels_store.get(ticker) or {}
    drop_entry = drop_chip_store.get(ticker) or {}
    has_support = bool(support_entry.get("has_support"))
    psychology_bucket = _sentiment_bucket(row.get("psychology"))
    scored_at = score_row.get("scored_at")
    out = {
        "Rank": rank,
        "Ticker": ticker,
        "Company": row.get("company_name"),
        "Country/Market": peer_context.market_for(ticker),
        "Sector": row.get("sector"),
        "Research Score": row.get("composite"),
        "Value Score": row.get("value_score"),
        "MOS %": row.get("mos_pct"),
        "Price": row.get("price"),
        "Currency": row.get("currency"),
        "Intrinsic Value": row.get("intrinsic_value"),
        "Quality (v1)": qm.get("quality"),
        "Quality v2": qm.get("quality_v2"),
        "Moat": qm.get("moat"),
        "Dividend %": row.get("dividend_yield_pct"),
        "Psychology label": psychology_bucket.capitalize() if psychology_bucket else None,
        "Support date": support_entry.get("support_date") if has_support else None,
        "Support price": support_entry.get("support_price") if has_support else None,
        "% above support": support_entry.get("pct_above_support") if has_support else None,
        "Support 5y+ low": ("yes" if support_entry.get("support_is_5y_low") else "no") if has_support else None,
        "3y peak date": drop_entry.get("peak_date"),
        "3y peak price": drop_entry.get("peak_price"),
        "% below 3y peak": drop_entry.get("drop_pct"),
        "In Top 200 (rank)": (top200_rank_map or {}).get(ticker),
        "On Quality on sale (rank)": (qos_rank_map or {}).get(ticker),
        "Market structure": score_row.get("market_structure"),
        "Munger-quality": score_row.get("munger_quality"),
        "Big wave": score_row.get("big_wave"),
        "Easy decision": score_row.get("one_foot_hurdle"),
        "Current headwind": score_row.get("current_headwind"),
        "Research read date": scored_at[:10] if scored_at else None,
        "Recently added date": (streak_start_map or {}).get(ticker),
        "Spread %": _tradability_spread_pct(ticker),
    }
    if gap_to_cutoff is not None:
        out["Gap to cut-off"] = gap_to_cutoff
    return out


def _render_top200_export_button(tab_key, ranked_fn, *, quality_moat_map, top200_rank_map,
                                  qos_rank_map, streak_start_map, gap_map=None,
                                  extra_column=None, lang="en"):
    """The owner-only "⬇ Download (Excel)" pill - first row of a Top
    200 tab's own content, right-aligned on its own line, below the
    tab bar and above the first card (the caller places this call
    before its own render_fn()). Visible/triggerable ONLY for _is_
    owner_for_refresh() - the SAME owner check every other admin-only
    control on this page already uses; every other visitor, signed in
    or not, gets nothing on this line at all, not even a disabled
    button.

    A plain data-URI <a download> link rather than st.download_button()
    - CLAUDE.md's own Streamlit trap note says unsafe_allow_html=True
    strips `onclick`, but this needs no `onclick` at all: the browser's
    native `download` attribute on an ordinary anchor tag triggers the
    save with one click and no dialog, while staying full HTML/CSS so
    it can be styled as this site's own small outlined pill chip
    instead of Streamlit's native button chrome, exactly the Director's
    own spec. `ranked_fn` (zero-arg callable) is called ONLY after the
    owner check passes - an ordinary visitor's render never pays even
    the cheap row-selection cost. An empty tab (ranked_fn() returns
    nothing) renders no button at all."""
    if not _is_owner_for_refresh():
        return
    ranked = ranked_fn()
    if not ranked:
        return
    rows = [
        _top200_export_row(
            i, row, quality_moat_map=quality_moat_map, top200_rank_map=top200_rank_map,
            qos_rank_map=qos_rank_map, streak_start_map=streak_start_map,
            gap_to_cutoff=(gap_map or {}).get(row["ticker"]),
        )
        for i, row in ranked
    ]
    xlsx_bytes = data_export_engine.build_top200_tab_workbook(rows, extra_column=extra_column)
    b64 = base64.b64encode(xlsx_bytes).decode("ascii")
    file_name = data_export_engine.top200_export_filename(tab_key)
    label = html.escape(_t("export_button", lang))
    st.markdown(
        "<div style='display:flex;justify-content:flex-end;margin-bottom:8px;'>"
        "<a href='data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;"
        f"base64,{b64}' download='{html.escape(file_name)}' "
        "style='display:inline-flex;align-items:center;gap:5px;border-radius:999px;"
        "padding:4px 14px;font-size:11.5px;font-weight:700;background:transparent;"
        "border:1px solid #2a3f63;color:#8aa0b8;text-decoration:none;cursor:pointer;'>"
        f"⬇ {label}</a></div>",
        unsafe_allow_html=True,
    )


def _handle_refresh_all_click(lang):
    """The Refresh all button's own click handler - kept as a separate,
    directly-callable function (rather than inlined into the button's
    `if st.button(...):` block) specifically so it can be unit-tested
    on its own, bypassing the button widget entirely, proving the
    SERVER-SIDE re-check refuses a non-owner even when this is reached
    directly (a forged session-state click, a stale rerun, or any other
    path that skips _render_refresh_all_control()'s own is-owner check
    before getting here). This re-check is independent of that one -
    it does not trust having already been gated by the caller. Returns
    the submitted batch id, or None (nothing to refresh, or refused)."""
    if not _is_owner_for_refresh():
        st.error("This action isn't available.")
        return None
    with st.spinner(_t("refresh_all_running", lang)):
        batch_id = top100_engine.refresh_all()
    if batch_id:
        st.success(_t("refresh_all_submitted", lang, batch_id=batch_id))
    else:
        st.info(_t("refresh_all_nothing", lang))
    return batch_id


def _render_refresh_all_control(lang):
    """Owner-only "Refresh all" button - top100_engine.refresh_all()'s
    own UI trigger (Commit 1 of the original Top 100 task built the
    engine function; nothing ever called it from the page until now).
    Two INDEPENDENT checks, on purpose: this one, before the button is
    even rendered - a non-owner sees NOTHING here at all, not a
    disabled button, not an error, no trace - and a second one inside
    _handle_refresh_all_click() itself, so a non-owner who somehow
    triggers the click callback without this render check having run
    still gets refused server-side before top100_engine.refresh_all()
    - which spends real Claude API cost - is ever called. No visitor-
    reachable path can reach refresh_all() without passing BOTH."""
    if not _is_owner_for_refresh():
        return
    if st.button(_t("refresh_all_button", lang), key="top100_refresh_all_btn"):
        _handle_refresh_all_click(lang)


# Top 100 filter row (render-only, zero Opus cost, owner-approved mock
# "mock_top100_filters.html", 1 Oct 2026). FOUR independent, AND-
# combined display filters on the four v4/v5 verdict fields already
# shown in _competitive_landscape_html() above - no engine/store/
# ranking change, filters only ever hide/show rows already on the
# page. FILTER_ALL ("all") means "no constraint on this field" for
# every one of the four.
FILTER_ALL = "all"

_FILTER_SESSION_KEYS = (
    "top100_filter_munger", "top100_filter_wave",
    "top100_filter_hurdle", "top100_filter_structure",
)

# TASK 121A2 (Director-directed, urgent, 27 Dec 2026) - PART A3's own
# Up/Flat/Down filter. Deliberately its OWN session key, never folded
# into _FILTER_SESSION_KEYS/_passes_filters()'s own dict mechanism -
# that mechanism only ever reads score_row (top100_engine's own AI
# dimension verdicts); estimate-revision direction comes from a
# COMPLETELY different source (signal_record_store, TASK 121A) that
# score_row has no field for, so widening _passes_filters() itself to
# also take a ticker + a direction lookup would be a real, LIVE-PAGE-
# WIDE behavior change to a function test_top100_filters.py already
# covers as a pure function over score_row alone - this stays
# independent and additive instead: see _estimate_revision_filter_
# selected()/_ranked_rows_after_filters()'s own extra step below.
_ESTIMATE_REVISION_FILTER_SESSION_KEY = "top100_filter_estimate_revision"
# Separate from the widget's own key above - see _render_filter_bar()'s
# own comment right before it writes this key for why: Streamlit's
# segmented_control stores its RAW (translated-label) value under its
# own key, never the converted FILTER_ALL/"up"/"down"/"flat" value
# _segmented_filter() computes from it, so _estimate_revision_filter_
# selected() below reads THIS key instead.
_ESTIMATE_REVISION_FILTER_RESOLVED_KEY = "top100_filter_estimate_revision_resolved"


def _passes_filters(score_row, filters):
    """True iff `score_row` satisfies every active filter in `filters`
    (dict of field -> selected value, FILTER_ALL meaning no constraint
    on that field). A row with no score_row at all (the bottom-shelf/
    AWAITING case), a not_rated row (whose four verdict fields are
    force-set to None - see top100_engine's own parsing), a previous-
    rubric fallback row lacking this field, and a genuinely declined
    verdict are all indistinguishable here - every one of them simply
    has score_row.get(field) is None, which only a FILTER_ALL selection
    lets through, exactly the task's own rule. Never called on the
    bottom shelf itself - that shelf is never filtered (see
    _render_full100_tab/_render_top20_australia_tab below)."""
    for field, selected in filters.items():
        if selected == FILTER_ALL:
            continue
        if not score_row or score_row.get(field) != selected:
            return False
    return True


def _estimate_revision_filter_selected():
    """TASK 121A2 (Director-directed, urgent, 27 Dec 2026): the Up/
    Flat/Down filter's own current selection, read directly from
    session_state rather than threaded through as a parameter - same
    "no behavior change for an existing caller that doesn't know
    about this filter" additive shape as every optional kwarg
    elsewhere in this module. FILTER_ALL (no constraint) whenever the
    widget hasn't been rendered yet THIS session, or when called
    outside a real Streamlit script run at all (e.g. test_top100_
    filters.py's own direct calls to _ranked_rows_after_filters() -
    confirmed harmless: st.session_state.get() on a missing key
    outside a real session just returns the default, never raises)."""
    try:
        return st.session_state.get(_ESTIMATE_REVISION_FILTER_RESOLVED_KEY, FILTER_ALL)
    except Exception:
        return FILTER_ALL


def _ranked_rows_after_filters(rows, filters):
    """[(rank, row), ...] for `rows` (already in this tab's final
    sorted/sliced order) with each row's RANK assigned from its
    position in THIS list (1-based) BEFORE the filter is applied, then
    filtered - so a row the filter hides never shifts a later row's
    rank up to fill the gap ("never renumber", the task's own rule).
    Every filter FILTER_ALL is a no-op: same rows/ranks as always
    rendered before this feature existed.

    TASK 121A2's own Up/Flat/Down estimate-revision filter is applied
    as one MORE, independent AND-step after the existing four (see
    _estimate_revision_filter_selected()'s own docstring for why it's
    deliberately not folded into `filters`/_passes_filters() itself) -
    a no-op (FILTER_ALL) leaves this function's own return value byte-
    identical to before this task."""
    ranked = list(enumerate(rows, start=1))
    if filters:
        ranked = [(i, row) for i, row in ranked if _passes_filters(row.get("score_row"), filters)]
    selected = _estimate_revision_filter_selected()
    if selected != FILTER_ALL:
        tickers = [row.get("ticker") for _, row in ranked if row.get("ticker")]
        lookup = estimate_revision_render.direction_lookup_for_filter(tickers)
        ranked = [(i, row) for i, row in ranked if lookup.get(row.get("ticker")) == selected]
    return ranked


def _segmented_filter(label_key, field_values, option_label_keys, session_key, lang):
    """One All/.../... st.segmented_control filter widget - same
    widget/pattern as _render_sort_bar()'s own picker just below, each
    with its own session-state key= for persistence across reruns and
    every tab. Returns the selected field VALUE (one of `field_values`)
    or FILTER_ALL."""
    all_label = _t("filter_option_all", lang)
    option_labels = [all_label] + [_t(k, lang) for k in option_label_keys]
    label_text = _t(label_key, lang)
    st.caption(label_text)
    choice = st.segmented_control(
        label_text, option_labels, default=all_label,
        key=session_key, label_visibility="collapsed",
    ) or all_label
    if choice == all_label:
        return FILTER_ALL
    return field_values[option_labels.index(choice) - 1]


def _render_filter_bar(lang, enriched):
    """The filter row itself - FOUR independent segmented-control
    filters, AND-combined, directly beneath the sort bar, shared across
    every tab (same session-state-key persistence convention
    _render_sort_bar() already uses). Display-only: never touches
    top100_engine/top100_store/ranking_engine and never re-ranks or
    renumbers a row - see _ranked_rows_after_filters() above, called
    separately by each tab's own render function with this same
    returned dict.

    The "Showing N of M" result caption + "clear filters" button
    render here ONCE, against the GLOBAL `enriched` pool (every row,
    rated or not - a shelf/not_rated row's own score_row naturally
    fails any non-FILTER_ALL check, so it's correctly excluded from the
    matched count while the unfiltered total, `len(enriched)`, still
    counts it) - matching the owner-approved mock's own single result
    line (M always reflects the LIVE pool size, never a literal); each
    tab additionally applies the SAME filters dict to its own row list
    (never duplicating this caption/button per tab)."""
    st.caption(_t("filter_heading", lang))
    _c1, _c2, _c3, _c4 = st.columns(4)
    with _c1:
        munger = _segmented_filter(
            "filter_munger_label", top100_engine._ALLOWED_MUNGER_QUALITY,
            ("filter_option_yes", "filter_option_no"), "top100_filter_munger", lang,
        )
    with _c2:
        wave = _segmented_filter(
            "filter_wave_label", top100_engine._ALLOWED_BIG_WAVE,
            ("filter_option_tailwind", "filter_option_flat", "filter_option_headwind"),
            "top100_filter_wave", lang,
        )
    with _c3:
        hurdle = _segmented_filter(
            "easy_decision_label", top100_engine._ALLOWED_ONE_FOOT_HURDLE,
            ("filter_option_yes", "filter_option_no"), "top100_filter_hurdle", lang,
        )
    with _c4:
        structure = _segmented_filter(
            "market_structure_label", top100_engine._ALLOWED_MARKET_STRUCTURES,
            tuple(f"structure_{s}" for s in top100_engine._ALLOWED_MARKET_STRUCTURES),
            "top100_filter_structure", lang,
        )
    # TASK 121A2 (Director-directed, urgent, 27 Dec 2026): the Up/
    # Flat/Down filter gets its OWN, separate st.columns() call -
    # never folded into the st.columns(4) call above - so that EXISTING
    # call's own arity never varies by viewer. A conditional st.columns(
    # 5)/st.columns(4) swap based on owner status was tried first and
    # reproducibly broke AppTest's own rendering of the Full 200 tab's
    # card loop for the owner case specifically (confirmed via a
    # minimal repro and via test_director_task50_top200_excel_export.py
    # regressing) - this keeps the original call untouched and adds a
    # second, independent one instead, which does not have that problem.
    _show_revision_filter = estimate_revision_render.visible_to_current_viewer()
    estimate_revision_selected = FILTER_ALL
    if _show_revision_filter:
        _rev_col, _, _, _ = st.columns(4)
        with _rev_col:
            estimate_revision_selected = _segmented_filter(
                "estimate_revision_filter_label", ("up", "flat", "down"),
                ("estimate_revision.direction.up", "estimate_revision.direction.flat",
                 "estimate_revision.direction.down"),
                _ESTIMATE_REVISION_FILTER_SESSION_KEY, lang,
            )
    # _segmented_filter()'s own widget key (_ESTIMATE_REVISION_FILTER_
    # SESSION_KEY) holds Streamlit's own RAW widget value once the
    # widget has actually been created - the TRANSLATED LABEL ("All"/
    # "Up"/...), never the converted FILTER_ALL/"up"/"down"/"flat"
    # _segmented_filter() itself returns. _estimate_revision_filter_
    # selected() (called later, once per tab, from _ranked_rows_after_
    # filters()) needs THIS converted value, not the raw widget one -
    # stored here, in its own separate key, every render (a no-op
    # when the widget was never shown: it's simply left at FILTER_ALL,
    # correctly treated as "no constraint" below)."""
    st.session_state[_ESTIMATE_REVISION_FILTER_RESOLVED_KEY] = estimate_revision_selected
    filters = {
        "munger_quality": munger, "big_wave": wave,
        "one_foot_hurdle": hurdle, "market_structure": structure,
    }

    total = len(enriched)
    matched = sum(1 for r in enriched if _passes_filters(r.get("score_row"), filters))
    if _show_revision_filter and estimate_revision_selected != FILTER_ALL:
        _lookup = estimate_revision_render.direction_lookup_for_filter(
            [r.get("ticker") for r in enriched if r.get("ticker")])
        matched = sum(
            1 for r in enriched
            if _passes_filters(r.get("score_row"), filters)
            and _lookup.get(r.get("ticker")) == estimate_revision_selected
        )
    any_active = any(v != FILTER_ALL for v in filters.values()) or estimate_revision_selected != FILTER_ALL
    if any_active:
        _cap_col, _btn_col = st.columns([5, 1])
        with _cap_col:
            st.caption(_t("filter_result_active", lang, n=matched, total=total))
        with _btn_col:
            # Streamlit trap (CLAUDE.md): unsafe_allow_html strips
            # onclick, so "clear filters" is a real st.button, never a
            # styled <a>/onclick link - clicking it drops the four
            # session-state keys and reruns immediately so every tab's
            # own widgets reset to "All" on this same interaction.
            if st.button(_t("filter_clear_button", lang), key="top100_filter_clear"):
                for k in _FILTER_SESSION_KEYS:
                    st.session_state.pop(k, None)
                st.session_state.pop(_ESTIMATE_REVISION_FILTER_SESSION_KEY, None)
                st.rerun()
    else:
        st.caption(_t("filter_result_all", lang, n=matched, total=total))
    return filters


def _render_sort_bar(lang):
    """Point 2's four-way sort bar, above the tabs, applying to every
    tab - one shared selection (st.segmented_control's own key= gives
    it session-state persistence across reruns), same widget/pattern
    app.py's own language picker and "new money" mode picker already
    use (st.segmented_control(...) or default_label, since the widget
    can return None if a user deselects it). Returns the active sort
    mode constant (SORT_RESEARCH by default)."""
    labels = {m: _t(f"sort_option_{m}", lang) for m in SORT_MODES}
    options = [labels[m] for m in SORT_MODES]
    default_label = labels[SORT_RESEARCH]
    st.caption(_t("sort_label", lang))
    choice_label = st.segmented_control(
        _t("sort_label", lang), options, default=default_label,
        key="top100_sort_bar", label_visibility="collapsed",
    ) or default_label
    label_to_mode = {v: k for k, v in labels.items()}
    sort_mode = label_to_mode.get(choice_label, SORT_RESEARCH)
    st.caption(_t(f"sort_caption_{sort_mode}", lang))
    return sort_mode


def render_top100_page(lang="en"):
    """The Top 100 page's full content - app.py's page_top100() calls
    this after its own owner/TOP100_PUBLIC gate (see that function's
    own docstring) and _content_page_shell()/_bump_page_view()."""
    today = _dt.datetime.now(_dt.timezone.utc).strftime("%d %b %Y")
    # Commit 2 (2 Oct 2026, owner-directed): one muted caption directly
    # under the page title (_content_page_shell()'s own "Top 200"
    # heading, rendered by app.py's page_top100() right before this
    # function is called) - so a reader knows what #1 means before
    # scanning the list, without digging into the methodology expander
    # below. Render-only, no change to selection/scoring/sort order.
    st.caption(_t("ranking_caption", lang))
    st.markdown(
        "<div style='color:#8aa0b8;font-size:12.5px;margin-bottom:10px;'>"
        f"{html.escape(_t('subtitle', lang, model=top100_engine.MODEL_TOP100, date=today))}</div>",
        unsafe_allow_html=True,
    )

    with st.expander(_t("methodology_heading", lang), expanded=False):
        st.markdown(f"**{_t('subtitle', lang, model=top100_engine.MODEL_TOP100, date=today)}**")
        st.markdown(_t("methodology_pipeline", lang))
        st.markdown(_t("methodology_body", lang))
        st.markdown(_t("methodology_decircularisation", lang))
        st.markdown(_t("methodology_headwind", lang))
        st.markdown(_t("methodology_munger_wave", lang))
        st.markdown(_t("methodology_filters", lang))
        st.markdown(_t("methodology_dcf_unreliable", lang))
        st.markdown(f"**{_t('methodology_weights_heading', lang)}**")
        # Top 100 Ranking Rework: each dimension's own weight (sums to
        # top100_engine.DIMENSION_WEIGHT_TOTAL, 83 today), rescaled onto
        # a 0-100 feel the same way composite_score() itself does -
        # simple integer rounding lands on exactly 100 for the current
        # ten weights (14+12+12+12+12+10+10+7+6+5), so the table the
        # task asked for ("the ten dimensions summing to 100") is
        # exact, not approximate, for today's weights.
        weight_lines = [
            f"- {_t(f'dim_{key}', lang)}: "
            f"{round(weight * 100.0 / top100_engine.DIMENSION_WEIGHT_TOTAL)}"
            for key, _label, weight in top100_engine.DIMENSIONS
        ]
        st.markdown("\n".join(weight_lines))
        st.markdown(f"**{_t('sort_heading', lang)}**")
        sort_lines = [
            f"- **{_t(f'sort_option_{m}', lang)}** — {_t(f'sort_caption_{m}', lang)}"
            for m in SORT_MODES
        ]
        st.markdown("\n".join(sort_lines))
        st.markdown(_t("methodology_au_extension", lang))

    _render_refresh_all_control(lang)

    pool = top100_store.current_pool()
    if not pool:
        st.info(_t("no_data", lang))
        return

    enriched = _enriched_pool()
    # Top 100 Commit 5 (25 Sep 2026, owner-reported, industry mock):
    # loaded ONCE per page render, not once per row - a plain JSON file
    # read (no live fetch), cheap enough to always compute even when
    # every ticker's tag ends up sector-only (a ticker missing from
    # this dict just gets sector alone, or no tag at all - see _industry_
    # tag_html()'s own docstring).
    finer_industry = _finer_industry_by_ticker()

    # TASK 13 (18 Oct 2026, Director-directed, URGENT): counts over
    # `enriched` (whose "currency" _enrich_rows() recomputes via
    # trading_currency_for()), NOT the raw `pool` rows above - `pool`
    # still carries whatever top100_engine.py's own selection pass
    # last stored, which is wrong for every .L/.TO/European ticker
    # until the next 23:00 UTC selection re-runs under this task's own
    # top100_engine.py fix. `len(pool)` alone (just a row count) is
    # unaffected by the currency bug and stays as-is.
    usd_count = sum(1 for r in enriched if r["currency"] == "USD")
    st.caption(_t("currency_banner", lang, count=usd_count, total=len(pool)))

    # Director's TASK 7, final version (14 Oct 2026): one tab per OTHER
    # market actually present in the pool - _new_market_tab_plan() is
    # the one place that decides which markets get a tab and in what
    # order (rules 2-4), so this function never hand-lists a country
    # name. TASK 49 (12 Nov 2026, Director-directed) moved WHERE this
    # group sits in the overall tab order (see the _tab_specs assembly
    # below) - this function's own market selection/ordering is
    # unchanged by that task.
    market_plan = _new_market_tab_plan(enriched)

    # TASK 24 (Director-directed, 29 Oct 2026, test stage): foreign-US-
    # listed classification, loaded ONCE per render - see _foreign_us_
    # listed_home_country_by_ticker()'s own docstring. Gated behind
    # TOP20_FOREIGN_TAB_LIVE (unset/"0" - only the owner sees the new
    # tab and the USA-only split, every other viewer sees today's page
    # exactly as before this task; "1" - live for everyone). The owner
    # flips this on Railway by hand after reviewing test-stage results
    # - this task never touches it.
    _foreign_home_country = _foreign_us_listed_home_country_by_ticker()
    _foreign_tab_live = os.environ.get("TOP20_FOREIGN_TAB_LIVE", "0").strip() == "1"
    _show_foreign_tab = _foreign_tab_live or _is_owner_for_refresh()
    _foreign_tickers = set(_foreign_home_country) if _show_foreign_tab else None

    # TASK 99 (Director-directed, owner-approved, 10 Dec 2026): the
    # remaining tab-visibility gates, hoisted up from where they used
    # to be computed (further below, right before each gate's own
    # EXPENSIVE result lookup, which stays exactly where it was) so
    # the changes box - rendered here, in the box's own ORIGINAL
    # position, directly above the sort/filter bar - can know whether
    # to offer the Rising Stars option at all. Every one of these is a
    # cheap, side-effect-free env-var/owner-check read, safe to call
    # this much earlier with no change in behaviour; each one's own
    # later re-assignment (further below) is removed, not duplicated.
    _show_quality_on_sale_tab = _quality_on_sale_live() or _is_owner_for_refresh()
    _show_near_cutoff_tab = top100_engine.top200_sticky_buffer_live() or _is_owner_for_refresh()
    _show_risk_reward_tab = top100_engine.top200_risk_reward_live() or _is_owner_for_refresh()
    _show_rising_stars_tab = rising_stars_engine.top200_rising_stars_live() or _is_owner_for_refresh()
    # TASK 108C (Director-directed, 24 Dec 2026): Temporary setback is
    # now a tab inside this page (right after Rising Stars) rather than
    # its own standalone page/nav entry - same TEMP_SETBACK_PUBLIC/
    # owner visibility rule as before, just relocated.
    _show_temp_setback_tab = temp_setback_render.TEMP_SETBACK_PUBLIC or _is_owner_for_refresh()
    # TASK 116 (Director-directed, 26 Dec 2026): "Cyclical gems" - a new
    # tab inside this page, after Temporary setback (item 6) - same
    # CYCLICAL_GEMS_PUBLIC/owner visibility rule.
    _show_cyclical_gems_tab = cyclical_gems_render.CYCLICAL_GEMS_PUBLIC or _is_owner_for_refresh()
    # TASK 99c (Director/owner-directed, 12 Dec 2026): ONE box with a
    # radio selector (Top 200/Quality on sale/Rising Stars), replacing
    # TASK 99/99b's tab-following mechanism entirely - see _render_
    # changes_box_selector()'s own docstring for why (it never worked,
    # desktop or mobile, and left an empty gap under the box). BOTH
    # the Quality on sale and Rising Stars OPTIONS are gated (same
    # tab-visibility gates those tabs themselves use, just below) -
    # a viewer who can't see a tab is never offered a changes view
    # for data they have no other way to see.
    _render_changes_box_selector(enriched, lang, show_rising_stars=_show_rising_stars_tab,
                                  show_qos=_show_quality_on_sale_tab)

    sort_mode = _render_sort_bar(lang)
    filters = _render_filter_bar(lang, enriched)

    # TASK 30 (Director-directed, 4 Nov 2026, Part A): "Recently added"
    # badges, computed ONCE over the FULL universe (global pool + ASX
    # extension - every ticker that can render as a card on ANY tab,
    # incl. the Australia tab's own extension-only members) and passed
    # down to every tab below, same "load once, look up per row"
    # convention finer_industry already uses. recent_badge_map() itself
    # returns {} entirely (no badges, for anyone) while TOP200_RECENT_
    # BADGE_LIVE is closed and the current viewer isn't the owner.
    _recent_badge_tickers = (
        {r["ticker"] for r in enriched}
        | {r["ticker"] for r in top100_store.current_asx_extension()}
    )
    _recent_badges = recent_badge_map(_recent_badge_tickers, lang)

    # TASK 42 item 6b (Director-directed, 8 Nov 2026) - "Quality on
    # sale" tab: same TOP200_QUALITY_ON_SALE_LIVE/owner-override gate
    # shape as _show_foreign_tab above. A gated-off viewer gets the
    # exact same tab_labels list (and tab count) as before this task.
    # (_show_quality_on_sale_tab itself is now computed earlier - TASK
    # 99 - so the "what changed" boxes above can use it too; only its
    # own expensive result lookup stays here.)

    # TASK 44 item 10 (Director-directed, 11 Nov 2026) - cross-list
    # chips: computed ONCE here, under the SAME gate as the tab itself
    # (_show_quality_on_sale_tab), and passed down to both the Full 200
    # tab (for the "Also on Quality on sale" chip) and the "Quality on
    # sale" tab itself (for the "Also in Top 200" chip) - never
    # computed per-row, and never computed at all for a gated-off
    # viewer (both maps stay {} below, so neither tab's chip call site
    # ever fires _cross_list_chip_html()).
    _qos_result = None
    _qos_rank_map = {}
    _top200_rank_map = {}
    _qos_badges = {}
    if _show_quality_on_sale_tab:
        _top200_rank_map = _global_value_score_ranks(enriched)
        try:
            _qos_result = top100_engine.quality_on_sale_candidates()
            _qos_rank_map = {
                c["ticker"]: i for i, c in enumerate(_qos_result.get("candidates") or [], start=1)
            }
            # TASK 61 (Director-directed, 15 Nov 2026): the Quality on
            # sale tab's OWN "Recently added" badge, from its OWN streak
            # history (top100_store.current_qos_streak_start_dates()) -
            # never _recent_badges (Top 200 pool membership) above. Only
            # this one tab ever reads _qos_badges; every other tab below
            # keeps passing _recent_badges, unchanged.
            _qos_badges = qos_recent_badge_map(
                [c["ticker"] for c in (_qos_result.get("candidates") or [])], lang)
        except Exception as e:
            print(f"[quality_on_sale] render_top100_page: cross-list rank map failed: {e}")

    # TASK 48 part B (Director-directed, 12 Nov 2026) - "Near the cut-
    # off" tab: same TOP200_STICKY_BUFFER_LIVE/owner-override gate
    # shape as _show_quality_on_sale_tab above (one shared switch for
    # the whole of TASK 48, per the Director's own framing). Reuses
    # `_qos_rank_map` above for its own "Also on Quality on sale"
    # cross-list chip - never a second rank map of its own.
    # (_show_near_cutoff_tab itself is now computed earlier - TASK 99.)
    _ncu_result = None
    if _show_near_cutoff_tab:
        try:
            _ncu_result = top100_engine.near_cutoff_candidates()
        except Exception as e:
            print(f"[near_cutoff] render_top100_page: candidate lookup failed: {e}")

    # TASK 85 (Director-directed, 1 Dec 2026) - "Risk vs reward" tab:
    # same TOP200_*_LIVE/owner-override gate shape as every other
    # preview tab on this page (_show_near_cutoff_tab just above,
    # _show_quality_on_sale_tab/_show_foreign_tab further up) - a
    # logged-out visitor sees it only once the owner turns TOP200_
    # RISK_REWARD_LIVE on; until then it's owner-only via _is_owner_
    # for_refresh(), the same fail-closed check every other owner-only
    # control on this page already uses. (_show_risk_reward_tab itself
    # is now computed earlier - TASK 99.)

    # TASK 90 (Director-directed, owner-approved 3 Dec 2026) - "Top 20
    # Rising Stars" tab: same TOP200_*_LIVE/owner-override gate shape
    # as _show_risk_reward_tab just above. (_show_rising_stars_tab
    # itself is now computed earlier - TASK 99.)

    # TASK 50 (Director-directed, 12 Nov 2026) - owner-only Top 200
    # Excel export: the per-render context every tab's export button
    # needs, computed ONCE and ONLY for the owner (an ordinary visitor
    # never pays for any of this - every lookup below sits behind the
    # same _is_owner_for_refresh() check the button itself re-checks).
    # `_qos_by_ticker`/`_ncu_by_ticker` reuse the SAME enrichment
    # helpers _render_quality_on_sale_tab()/_render_near_cutoff_tab()
    # themselves call, so the export's own row set for those two tabs
    # is provably the same companies, same rated/unrated skip rule, as
    # what the tab actually displays.
    _quality_moat_map = {}
    _streak_start_map = {}
    _qos_streak_start_map = {}
    _qos_by_ticker = {}
    _ncu_by_ticker = {}
    if _is_owner_for_refresh():
        try:
            _quality_moat_map = top100_engine.quality_moat_by_ticker()
        except Exception as e:
            print(f"[top200_export] quality/moat lookup failed: {e}")
        try:
            _export_tickers = set(_recent_badge_tickers)
            if _qos_result:
                _export_tickers |= {c["ticker"] for c in (_qos_result.get("candidates") or [])}
            if _ncu_result:
                _export_tickers |= {c["ticker"] for c in (_ncu_result.get("candidates") or [])}
            _streak_start_map = top100_store.current_streak_start_dates(list(_export_tickers))
        except Exception as e:
            print(f"[top200_export] streak-start lookup failed: {e}")
        # TASK 61 (Director-directed, 15 Nov 2026): the Quality on sale
        # tab's own Excel export "added" column uses its OWN streak
        # history, never the Top 200 one above - same split as the
        # on-page badge (_qos_badges vs. _recent_badges).
        if _qos_result:
            try:
                _qos_streak_start_map = top100_store.current_qos_streak_start_dates(
                    [c["ticker"] for c in (_qos_result.get("candidates") or [])])
            except Exception as e:
                print(f"[top200_export] quality-on-sale streak-start lookup failed: {e}")
        if _qos_result:
            _qos_by_ticker = _quality_on_sale_candidate_rows(_qos_result.get("candidates") or [])
        if _ncu_result:
            _ncu_by_ticker = _near_cutoff_candidate_rows(_ncu_result.get("candidates") or [])

    def _export_button(tab_key, ranked_fn, gap_map=None, extra_column=None, streak_start_map=None):
        return lambda: _render_top200_export_button(
            tab_key, ranked_fn, quality_moat_map=_quality_moat_map,
            top200_rank_map=_top200_rank_map, qos_rank_map=_qos_rank_map,
            streak_start_map=streak_start_map if streak_start_map is not None else _streak_start_map,
            gap_map=gap_map, extra_column=extra_column, lang=lang)

    # TASK 49 (Director-directed, 12 Nov 2026) - the tab order is now:
    # Mixed | Quality on sale | Australia | USA | Foreign US-listed |
    # (one tab per other market present, _new_market_tab_plan()'s own
    # order) | Full 200 | Near the cut-off. Built as an ordered list of
    # (label, render) pairs rather than hand-computed tab indices (the
    # pre-TASK-49 approach, which only ever had to handle insertions at
    # the END of the list and had already grown fragile doing that) -
    # a gated-off tab is simply never appended, so every OTHER tab's
    # own position among `tabs` falls out automatically, satisfying
    # the Director's own "if a tab is gated off, the remaining tabs
    # keep this order" requirement with no index arithmetic anywhere.
    # Tab 0 (Mixed) is unconditionally first in this list, so Streamlit's
    # own "first tab is selected by default" behaviour keeps "Top 20 ·
    # Mixed" the default selected tab, unchanged from before this task.
    _tab_specs = []

    _tab_specs.append((
        _t("tab_mixed", lang),
        _export_button("mixed", lambda: _top20_tab_export_rows(enriched, sort_mode, filters=filters)),
        lambda: _render_top20_tab(
            enriched, lang, finer_industry, sort_mode, filters=filters, recent_badge_map=_recent_badges,
            quality_on_sale_rank_map=_qos_rank_map),
    ))

    if _show_quality_on_sale_tab:
        _tab_specs.append((
            _t("tab_quality_on_sale", lang),
            _export_button("quality_on_sale", lambda: _candidate_tab_export_rows(
                (_qos_result or {}).get("candidates") or [], _qos_by_ticker),
                streak_start_map=_qos_streak_start_map),
            lambda: _render_quality_on_sale_tab(
                lang, finer_industry, sort_mode, recent_badge_map=_qos_badges,
                top_200_rank_map=_top200_rank_map, candidates_result=_qos_result),
        ))

    _tab_specs.append((
        _t("tab_au", lang),
        _export_button("au", lambda: _australia_tab_export_rows(enriched, sort_mode, filters=filters)),
        lambda: _render_top20_australia_tab(
            enriched, lang, finer_industry, sort_mode, filters=filters, recent_badge_map=_recent_badges,
            quality_on_sale_rank_map=_qos_rank_map),
    ))

    _tab_specs.append((
        _t("tab_us", lang),
        _export_button("us", lambda: _top20_tab_export_rows(
            enriched, sort_mode, currency="USD", filters=filters, exclude_tickers=_foreign_tickers)),
        lambda: _render_top20_tab(
            enriched, lang, finer_industry, sort_mode, currency="USD", filters=filters,
            exclude_tickers=_foreign_tickers, recent_badge_map=_recent_badges,
            quality_on_sale_rank_map=_qos_rank_map),
    ))

    if _show_foreign_tab:
        _tab_specs.append((
            _t("tab_us_foreign", lang),
            _export_button("us_foreign", lambda: _top20_tab_export_rows(
                enriched, sort_mode, currency="USD", filters=filters, only_tickers=_foreign_tickers)),
            lambda: _render_top20_tab(
                enriched, lang, finer_industry, sort_mode, currency="USD", filters=filters,
                only_tickers=_foreign_tickers, home_country_by_ticker=_foreign_home_country,
                recent_badge_map=_recent_badges, quality_on_sale_rank_map=_qos_rank_map),
        ))

    for group_key, market_rows in market_plan:
        _tab_specs.append((
            _market_tab_label(group_key, lang),
            _export_button(
                _market_export_key(group_key),
                lambda market_rows=market_rows: _market_tab_export_rows(market_rows, sort_mode, filters=filters)),
            lambda group_key=group_key, market_rows=market_rows: _render_top20_market_tab(
                enriched, lang, finer_industry, sort_mode, market_rows, group_key,
                filters=filters, recent_badge_map=_recent_badges, quality_on_sale_rank_map=_qos_rank_map),
        ))

    _tab_specs.append((
        _t("tab_full", lang),
        _export_button("full_200", lambda: _full100_tab_export_rows(enriched, sort_mode, filters=filters)),
        lambda: _render_full100_tab(
            enriched, lang, finer_industry, sort_mode, filters=filters,
            recent_badge_map=_recent_badges, quality_on_sale_rank_map=_qos_rank_map),
    ))

    if _show_near_cutoff_tab:
        _ncu_gap_map = {c["ticker"]: c["gap_to_cutoff"] for c in ((_ncu_result or {}).get("candidates") or [])}
        _tab_specs.append((
            _t("tab_near_cutoff", lang),
            _export_button(
                "near_cutoff",
                lambda: _candidate_tab_export_rows((_ncu_result or {}).get("candidates") or [], _ncu_by_ticker),
                gap_map=_ncu_gap_map, extra_column="Gap to cut-off"),
            lambda: _render_near_cutoff_tab(
                lang, finer_industry, sort_mode, recent_badge_map=_recent_badges,
                quality_on_sale_rank_map=_qos_rank_map, candidates_result=_ncu_result),
        ))

    if _show_risk_reward_tab:
        # TASK 85 - no Excel export for this tab (not asked for); the
        # tuple's export slot is a no-op so the shared (label,
        # export_fn, render_fn) loop below needs no special-casing.
        _tab_specs.append((
            _t("tab_risk_reward", lang),
            lambda: None,
            lambda: _render_risk_reward_tab(enriched, lang),
        ))

    if _show_rising_stars_tab:
        # TASK 90 - no Excel export for this tab either.
        _tab_specs.append((
            _t("tab_rising_stars", lang),
            lambda: None,
            lambda: _render_rising_stars_tab(enriched, lang),
        ))

    if _show_temp_setback_tab:
        # TASK 108C - no Excel export for this tab either; render_tab()
        # already renders its own complete body (filters, list, empty
        # state) standalone.
        _tab_specs.append((
            _t("tab_temporary_setback", lang),
            lambda: None,
            lambda: temp_setback_render.render_tab(lang),
        ))

    if _show_cyclical_gems_tab:
        # TASK 116 (item 6) - no Excel export for this tab either;
        # render_tab() already renders its own complete body standalone,
        # same shape as Temporary setback's own tab just above.
        _tab_specs.append((
            _t("tab_cyclical_gems", lang),
            lambda: None,
            lambda: cyclical_gems_render.render_tab(lang),
        ))

    tabs = st.tabs([label for label, _export_fn, _render_fn in _tab_specs])
    for tab, (_label, export_fn, render_fn) in zip(tabs, _tab_specs):
        with tab:
            export_fn()
            render_fn()

    # TASK 108C (Director-directed, 24 Dec 2026): an old /temporary-
    # setback link (page_temporary_setback() in app.py) sets this flag
    # then switches here - st.tabs() has no Python-level "default
    # selected" argument, so this one-shot script clicks the matching
    # tab button by its own visible text right after this render. Popped
    # (not just read) so it fires exactly once, never on a later normal
    # visit to this page. A no-op if the tab isn't present for this
    # viewer (e.g. gated off) or the button text doesn't match for any
    # reason - this must never raise or block the rest of the page.
    if st.session_state.pop("_top100_jump_to_tab", None) == "temporary_setback":
        import streamlit.components.v1 as _components
        _target_label = json.dumps(_t("tab_temporary_setback", lang))
        _components.html(
            f"""<script>
            (function() {{
                var h = window;
                try {{ if (window.parent && window.parent !== window && window.parent.document) {{ h = window.parent; }} }} catch (e) {{}}
                var doc = h.document;
                var target = {_target_label};
                var tries = 0;
                var timer = setInterval(function() {{
                    tries += 1;
                    var buttons = doc.querySelectorAll('[data-testid="stTabs"] button[role="tab"]');
                    for (var i = 0; i < buttons.length; i++) {{
                        if (buttons[i].textContent.trim() === target) {{
                            buttons[i].click();
                            clearInterval(timer);
                            return;
                        }}
                    }}
                    if (tries > 20) {{ clearInterval(timer); }}
                }}, 100);
            }})();
            </script>""",
            height=0,
        )
