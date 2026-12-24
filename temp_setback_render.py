"""
temp_setback_render.py

TASK 108B (Director-directed) - the "Temporary setback" tab's own page,
and the card-box HTML shared with every Top 200 page card (top100_
render.py calls card_box_html() directly - see that module's own
_headwind_line_html() call sites). app.py holds only the page function
(page_temporary_setback()) and its sign-in-wall gate - every other line
of this feature's UI lives here, same "*_render.py owns markup, app.py
owns the page function/owner gate/sign-in wall" split as Industries/
Commodities.

Never calls Yahoo, a news fetcher, or the AI - every function below only
reads temp_setback_store.py (plus a live, read-only lookup of MOS/
Quality from top100_store.py/top100_engine.py, reused rather than
duplicated - see _mos_quality_by_ticker()'s own docstring). The nightly
WRITE path lives entirely in temp_setback_engine.py/temp_setback_ai_
engine.py/scheduler_engine.py.

Switches (same {"1","true","yes","on"} truthy convention as every other
*_PUBLIC/*_AI_LIVE switch on this site):
  TEMP_SETBACK_PUBLIC   - unset/false: the tab and the card box on every
                          Top 200 card are owner-only.
  TEMP_SETBACK_AI_LIVE  - unset/false: no AI call is ever made, scheduled
                          or on-demand early (read by temp_setback_ai_
                          engine.ai_live(), not here - this module never
                          calls the AI itself, only reads what it saved).
"""
import html
import os

import i18n
import temp_setback_store


def _truthy(v):
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


TEMP_SETBACK_PUBLIC = _truthy(os.environ.get("TEMP_SETBACK_PUBLIC"))

CAUSE_TYPES = ("leadership_change", "acquisition", "legal_regulatory", "one_off_cost",
               "market_fear", "cyclical_dip")
SOURCE_TAB_KEYS = ("top_200", "quality_on_sale", "near_cutoff", "rising_stars")


def _t(key, lang, **kwargs):
    return i18n.t(key, lang, **kwargs)


def _is_owner():
    """Deferred, FAIL-CLOSED owner check - same shape as industries_
    render.py callers' own independent checks (this module has no
    top-level dependency on ai_gate/paywall_engine)."""
    try:
        import ai_gate
        import paywall_engine
        return bool(ai_gate.is_owner(paywall_engine.current_user_email()))
    except Exception:
        return False


def _mos_quality_by_ticker(tickers):
    """{ticker: {"mos_pct": float|None, "quality": float|None}} - MOS
    read straight from top100_store.current_pool()/current_asx_
    extension() rows (the only place it's already saved - a Quality on
    sale/Near the cut-off/Rising Stars-only ticker has none, exactly
    the Director's own "where available" instruction), Quality (v2,
    falling back to v1) from top100_engine.quality_moat_by_ticker() -
    the SAME lookup the owner-only Top 200 Excel export already uses,
    never a new query against a raw table."""
    import top100_engine
    import top100_store

    mos_by_ticker = {}
    for row in top100_store.current_pool() + top100_store.current_asx_extension():
        if row.get("mos_pct") is not None:
            mos_by_ticker[row["ticker"]] = row["mos_pct"]
    try:
        qm = top100_engine.quality_moat_by_ticker()
    except Exception:
        qm = {}
    out = {}
    for ticker in tickers:
        q = qm.get(ticker) or {}
        quality = q.get("quality_v2")
        if quality is None:
            quality = q.get("quality")
        out[ticker] = {"mos_pct": mos_by_ticker.get(ticker), "quality": quality}
    return out


def _source_tab_display(source_tabs, lang):
    named = [t for t in source_tabs if t != "not_rated"]
    labels = [_t(f"temp_setback.source_tab.{t}", lang) for t in named] or \
        [_t("temp_setback.source_tab.not_rated", lang)]
    if "not_rated" in source_tabs and named:
        labels.append(_t("temp_setback.source_tab.not_rated", lang))
    return ", ".join(labels)


def _cause_label(cause_type, lang):
    if not cause_type:
        return ""
    return _t(f"temp_setback.cause.{cause_type}", lang)


def passed_both_steps(tickers=None):
    """[ticker, ...] - tickers that passed Step 1 AND have a last-GOOD
    Step 2 explanation on file (never judged lasting, never rejected
    every attempt so far). `tickers` (optional) narrows to that subset
    - None (every page-level caller) returns every such ticker site-
    wide."""
    step1 = set(temp_setback_store.passed_step1_tickers())
    step2 = set(temp_setback_store.passed_step2_tickers())
    both = step1 & step2
    if tickers is not None:
        both &= set(tickers)
    return sorted(both)


def card_box_html(ticker, lang):
    """The card box every Top 200 page card shows below its own
    headwind line - "Temporary setback: <cause> · <what would make it
    permanent>" when `ticker` passed both steps, else "Temporary
    setback: None identified". The SAME text (box_prefix + the same
    cause/permanence wording) the tab's own entry shows for this
    ticker - see render_tab()'s own list rendering. Returns "" (the box
    simply isn't drawn) when TEMP_SETBACK_PUBLIC is off and the current
    viewer isn't the owner - "Owner sees everything" per the Director's
    own instruction, read fresh here rather than threaded through every
    caller."""
    if not TEMP_SETBACK_PUBLIC and not _is_owner():
        return ""
    prefix = html.escape(_t("temp_setback.box_prefix", lang))
    if ticker in passed_both_steps():
        explanation = temp_setback_store.get_explanation(ticker) or {}
        cause = _cause_label(explanation.get("cause_type"), lang)
        permanent = explanation.get("what_would_make_permanent") or ""
        body = html.escape(f"{cause} \u00b7 {permanent}" if cause else permanent)
    else:
        body = html.escape(_t("temp_setback.box_none", lang))
    return (
        "<div style='margin-top:6px;font-size:12.5px;color:#8aa0b8;'>"
        f"<b style='color:#a8b8cc;'>{prefix}:</b> {body}"
        "</div>"
    )


def _entry_for_ticker(ticker, universe_entry, lang):
    check_result = temp_setback_store.get_check_result(ticker) or {}
    checks = check_result.get("checks") or {}
    price_fall = (checks.get("price_fall") or {}).get("fall_from_3y_high_pct")
    explanation = temp_setback_store.get_explanation(ticker) or {}
    mq = _mos_quality_by_ticker([ticker])[ticker]
    return {
        "ticker": ticker,
        "company_name": universe_entry.get("company_name") or ticker,
        "source_tabs": universe_entry.get("source_tabs") or [],
        "source_tabs_display": _source_tab_display(universe_entry.get("source_tabs") or [], lang),
        "price_fall_pct": price_fall,
        "checks": checks,
        "cause_type": explanation.get("cause_type"),
        "cause_label": _cause_label(explanation.get("cause_type"), lang),
        "cause_sentence": explanation.get("cause_sentence"),
        "why_temporary": explanation.get("why_temporary"),
        "what_would_make_permanent": explanation.get("what_would_make_permanent"),
        "mos_pct": mq.get("mos_pct"), "quality": mq.get("quality"),
    }


def passed_entries(lang):
    """[entry, ...] - one dict per ticker that passed both steps,
    sorted by price fall descending (the Director's own "Sort by price
    fall" rule) - the tab's own full, unfiltered list."""
    universe = temp_setback_store.get_universe()
    tickers = passed_both_steps()
    entries = [_entry_for_ticker(t, universe.get(t) or {}, lang) for t in tickers]
    entries.sort(key=lambda e: (e["price_fall_pct"] is None, -(e["price_fall_pct"] or 0)))
    return entries


def _entry_card_html(entry, lang):
    checks_passed = ", ".join(
        name.replace("_", " ") for name in
        ("price_fall", "still_profitable", "good_growth", "margins_intact", "sound_finances", "enough_history")
        if (entry["checks"].get(name) or {}).get("pass")
    )
    fall_text = f"{entry['price_fall_pct']:.1f}%" if entry["price_fall_pct"] is not None else "-"
    mos_text = f"{entry['mos_pct']:.0f}%" if entry.get("mos_pct") is not None else "-"
    quality_text = f"{entry['quality']:.0f}" if entry.get("quality") is not None else "-"
    cause_block = (
        f"<div><b>{html.escape(_t('temp_setback.cause_label', lang))}:</b> "
        f"{html.escape(entry['cause_label'])} \u2014 {html.escape(entry['cause_sentence'] or '')}</div>"
        f"<div><b>{html.escape(_t('temp_setback.why_temporary_label', lang))}:</b> "
        f"{html.escape(entry['why_temporary'] or '')}</div>"
        f"<div><b>{html.escape(_t('temp_setback.what_would_make_permanent_label', lang))}:</b> "
        f"{html.escape(entry['what_would_make_permanent'] or '')}</div>"
    ) if entry["cause_type"] else f"<div>{html.escape(_t('temp_setback.ai_pending', lang))}</div>"
    return (
        "<div style='border:1px solid #2a3f63;border-radius:10px;padding:10px 14px;"
        "margin-bottom:8px;background:#111b2e;font-size:13px;color:#c6d3e6;'>"
        "<div style='display:flex;justify-content:space-between;align-items:center;'>"
        f"<div><b style='color:#e6edf5;font-size:15px;'>{html.escape(entry['ticker'])}</b> "
        f"<span style='color:#8aa0b8;'>{html.escape(entry['company_name'])}</span></div>"
        f"<a href='/deep-dive?ticker={html.escape(entry['ticker'])}' target='_self' "
        f"style='color:#2dd4bf;font-weight:700;text-decoration:none;'>"
        f"{html.escape(_t('temp_setback.deep_dive_link_label', lang))}</a>"
        "</div>"
        f"<div style='margin-top:4px;color:#8aa0b8;'>"
        f"{html.escape(_t('temp_setback.appears_on_label', lang))}: {html.escape(entry['source_tabs_display'])}"
        "</div>"
        f"<div style='margin-top:4px;'>{html.escape(_t('temp_setback.price_fall_label', lang))}: {fall_text} "
        f"&nbsp;\u00b7&nbsp; {html.escape(_t('temp_setback.mos_label', lang))}: {mos_text} "
        f"&nbsp;\u00b7&nbsp; {html.escape(_t('temp_setback.quality_label', lang))}: {quality_text}"
        "</div>"
        f"<div style='margin-top:4px;color:#8aa0b8;'>"
        f"{html.escape(_t('temp_setback.checks_passed_label', lang))}: {html.escape(checks_passed)}</div>"
        f"<div style='margin-top:6px;'>{cause_block}</div>"
        "</div>"
    )


def render_tab(lang="en"):
    """The "Temporary setback" tab body: filters (source tab, universe,
    cause type), the passed-both-steps list sorted by price fall, and
    the Director's own exact empty-state text when there is none."""
    import streamlit as st
    import peer_context

    st.caption(_t("temp_setback.subtitle", lang))
    entries = passed_entries(lang)
    if not entries:
        st.caption(_t("temp_setback.empty", lang))
        st.caption(_t("temp_setback.disclaimer", lang))
        return

    all_label = _t("temp_setback.filter_all", lang)
    source_tab_options = [all_label] + [_t(f"temp_setback.source_tab.{k}", lang) for k in SOURCE_TAB_KEYS]
    universes_present = sorted({peer_context.market_for(e["ticker"]) for e in entries if e["ticker"]})
    universe_options = [all_label] + universes_present
    cause_options = [all_label] + [_t(f"temp_setback.cause.{c}", lang) for c in CAUSE_TYPES]

    c1, c2, c3 = st.columns(3)
    with c1:
        source_choice = st.selectbox(_t("temp_setback.filter_source_tab_label", lang),
                                      source_tab_options, key="ts_filter_source_tab")
    with c2:
        universe_choice = st.selectbox(_t("temp_setback.filter_universe_label", lang),
                                        universe_options, key="ts_filter_universe")
    with c3:
        cause_choice = st.selectbox(_t("temp_setback.filter_cause_type_label", lang),
                                     cause_options, key="ts_filter_cause")

    source_key_by_label = {_t(f"temp_setback.source_tab.{k}", lang): k for k in SOURCE_TAB_KEYS}
    cause_key_by_label = {_t(f"temp_setback.cause.{c}", lang): c for c in CAUSE_TYPES}

    filtered = entries
    if source_choice != all_label:
        wanted = source_key_by_label.get(source_choice)
        filtered = [e for e in filtered if wanted in (e["source_tabs"] or [])]
    if universe_choice != all_label:
        filtered = [e for e in filtered if peer_context.market_for(e["ticker"]) == universe_choice]
    if cause_choice != all_label:
        wanted = cause_key_by_label.get(cause_choice)
        filtered = [e for e in filtered if e["cause_type"] == wanted]

    if not filtered:
        st.caption(_t("temp_setback.empty", lang))
    else:
        st.markdown("".join(_entry_card_html(e, lang) for e in filtered), unsafe_allow_html=True)
    st.caption(_t("temp_setback.disclaimer", lang))
