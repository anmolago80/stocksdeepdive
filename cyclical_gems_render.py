"""
cyclical_gems_render.py

TASK 116 (Director-directed, 26 Dec 2026) - the "Cyclical gems" tab
(item 6) and its Top 200 card-line dispatch (item 7). Same "*_render.py
owns markup, app.py owns the page function/owner gate" split as every
other *_render.py on this site. Never calls Yahoo, a news fetcher, or
the AI - every function below only reads cyclical_gems_store.py (plus
top100_store.py for the "Also in Top 200" badge, reused rather than
duplicated).

Switches (same {"1","true","yes","on"} truthy convention as every other
*_PUBLIC switch):
  CYCLICAL_GEMS_PUBLIC - unset/false: the tab and the card-line swap on
                         every Top 200 card are owner-only.
"""
import html
import os

import cyclical_gems_config as cgc
import cyclical_gems_engine
import cyclical_gems_store as store
import i18n


def _truthy(v):
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


CYCLICAL_GEMS_PUBLIC = _truthy(os.environ.get("CYCLICAL_GEMS_PUBLIC"))


def _t(key, lang, **kwargs):
    return i18n.t(key, lang, **kwargs)


def _is_owner():
    """Deferred, FAIL-CLOSED owner check - same shape as temp_setback_
    render._is_owner()."""
    try:
        import ai_gate
        import paywall_engine
        return bool(ai_gate.is_owner(paywall_engine.current_user_email()))
    except Exception:
        return False


_COLOR_HEX = {
    cgc.COLOR_GREEN: "#22c55e", cgc.COLOR_LIGHT_GREEN: "#86efac",
    cgc.COLOR_AMBER: "#f59e0b", cgc.COLOR_RED: "#ef4444",
}


def _colour_label(colour, lang):
    return _t(f"cyclical_gems.colour.{colour}", lang) if colour else _t("cyclical_gems.colour.pending", lang)


def is_cyclical(ticker):
    """Store-cached membership check (reads the last saved Step 0
    snapshot) - the cheap, render-time-safe check item 7's card-line
    dispatch uses, as opposed to temp_setback_engine.assessed_universe()
    's own LIVE computation (see that function's own docstring for why
    the two intentionally use different costs/freshness - this one runs
    on every card render, that one runs once a night)."""
    return store.is_cyclical(ticker)


def _top200_tickers():
    try:
        import top100_store
        return {r.get("ticker") for r in top100_store.current_pool() if r.get("ticker")}
    except Exception:
        return set()


def card_line_html(ticker, lang):
    """The Director's own item 7 Top 200 card-line REPLACEMENT for a
    cyclical company (swapped in by temp_setback_render.card_box_html()
    itself - see that function's own docstring for the single dispatch
    point): "Cyclical company - see Cyclical gems (<colour label>)" when
    on the tab, else "Cyclical company - <reason>" (the first failed
    check, or "not in today's top 20"). Returns "" when CYCLICAL_GEMS_
    PUBLIC is off and the viewer isn't the owner - same "owner sees
    everything" rule as Temporary setback's own box."""
    if not CYCLICAL_GEMS_PUBLIC and not _is_owner():
        return ""
    prefix = html.escape(_t("cyclical_gems.box_prefix", lang))
    saved = store.get_check_result(ticker)
    if saved is None:
        return ""
    colour = saved.get("colour")
    in_top20 = bool(saved.get("in_top20"))
    if colour is not None or (saved.get("overall") == "pass" and in_top20):
        body = _t("cyclical_gems.card_line_on_tab", lang, colour=_colour_label(colour, lang))
    else:
        reason = cyclical_gems_engine.card_line_reason(saved.get("result"), in_top20)
        body = _t("cyclical_gems.card_line_reason", lang, reason=reason or "")
    return (
        "<div style='margin-top:6px;font-size:12.5px;color:#8aa0b8;'>"
        f"<b style='color:#a8b8cc;'>{prefix}:</b> {html.escape(body)}"
        "</div>"
    )


def _line1(entry, lang):
    result = entry["result"]
    checks = result.get("checks") or {}
    fall = (checks.get("cycle_low") or {}).get("fall_from_3y_high_pct")
    drv = (checks.get("cycle_low") or {}).get("driver") or {}
    fall_text = f"-{fall:.0f}%" if fall is not None else "-"
    driver_text = drv.get("detail") or ""
    verdict_tag = "cycle, not company-specific" if entry.get("verdict") == cgc.VERDICT_CYCLICAL else ""
    return " \u00b7 ".join(p for p in (fall_text, driver_text, verdict_tag) if p)


def _line2(entry):
    checks = entry["result"].get("checks") or {}
    low_cost = checks.get("low_cost_producer") or {}
    balance = checks.get("strong_balance_sheet") or {}
    return " \u00b7 ".join(p for p in (
        low_cost.get("detail"), balance.get("detail"),
    ) if p)


def _line3(entry, lang):
    verdict = entry.get("verdict")
    confidence = entry.get("confidence")
    if not verdict:
        return _t("cyclical_gems.ai_pending", lang)
    watch = "; ".join(entry.get("watch_signals") or [])
    return (
        f"{_t('cyclical_gems.verdict_label', lang)}: {verdict} ({confidence}) \u00b7 "
        f"{_t('cyclical_gems.watch_label', lang)}: {watch}"
    )


def _entry_for_ticker(ticker, top200_tickers, universe, lang):
    saved = store.get_check_result(ticker)
    if saved is None:
        return None
    explanation = store.get_explanation(ticker) or {}
    company_name = (universe.get(ticker) or {}).get("company_name") or ticker
    return {
        "ticker": ticker, "company_name": company_name,
        "result": saved["result"], "colour": saved.get("colour"), "rank_score": saved.get("rank_score"),
        "verdict": explanation.get("verdict"), "confidence": explanation.get("confidence"),
        "what_turns_the_cycle": explanation.get("what_turns_the_cycle"),
        "peer_comparison": explanation.get("peer_comparison"),
        "watch_signals": explanation.get("watch_signals") or [],
        "what_would_be_structural": explanation.get("what_would_be_structural"),
        "sources": explanation.get("sources") or [],
        "also_in_top200": ticker in top200_tickers,
    }


def passed_entries(lang):
    """[entry, ...] - every ticker on today's top-20 (item 3's own cap)
    with a saved colour, sorted via cyclical_gems_engine.sort_key()
    (item 5's "Sort green -> light green -> amber -> red, biggest fall
    first")."""
    top200_tickers = _top200_tickers()
    universe = store.get_universe()
    tickers = store.top20_tickers()
    entries = [_entry_for_ticker(t, top200_tickers, universe, lang) for t in tickers]
    entries = [e for e in entries if e is not None]
    entries.sort(key=cyclical_gems_engine.sort_key)
    return entries


def _entry_card_html(entry, lang):
    colour = entry.get("colour") or cgc.COLOR_AMBER
    hex_color = _COLOR_HEX.get(colour, "#8aa0b8")
    badge = (
        f"<span style='margin-left:8px;color:#facc15;font-size:11.5px;'>"
        f"{html.escape(_t('cyclical_gems.also_in_top200_badge', lang))}</span>"
    ) if entry.get("also_in_top200") else ""
    sources_html = "".join(
        f"<div style='font-size:11px;color:#6b7f99;'>"
        f"<a href='{html.escape(s.get('link') or '#')}' target='_blank' style='color:#6b7f99;'>"
        f"{html.escape(s.get('title') or '')}</a> ({html.escape(s.get('date') or '')})</div>"
        for s in (entry.get("sources") or [])
    )
    full_analysis = (
        f"<div style='margin-top:6px;'><b>{html.escape(_t('cyclical_gems.what_turns_label', lang))}:</b> "
        f"{html.escape(entry.get('what_turns_the_cycle') or '')}</div>"
        f"<div><b>{html.escape(_t('cyclical_gems.peer_comparison_label', lang))}:</b> "
        f"{html.escape(entry.get('peer_comparison') or '')}</div>"
        f"<div><b>{html.escape(_t('cyclical_gems.structural_label', lang))}:</b> "
        f"{html.escape(entry.get('what_would_be_structural') or '')}</div>"
        f"<div style='margin-top:4px;'>{sources_html}</div>"
    ) if entry.get("verdict") else f"<div>{html.escape(_t('cyclical_gems.ai_pending', lang))}</div>"
    return (
        f"<div style='border:1px solid {hex_color};border-radius:10px;padding:10px 14px;"
        "margin-bottom:8px;background:#111b2e;font-size:13px;color:#c6d3e6;'>"
        "<div style='display:flex;justify-content:space-between;align-items:center;'>"
        f"<div><span style='display:inline-block;width:10px;height:10px;border-radius:50%;"
        f"background:{hex_color};margin-right:6px;'></span>"
        f"<b style='color:#e6edf5;font-size:15px;'>{html.escape(entry['ticker'])}</b> "
        f"<span style='color:#8aa0b8;'>{html.escape(entry['company_name'])}</span>{badge}</div>"
        f"<span style='color:{hex_color};font-weight:700;'>{html.escape(_colour_label(entry.get('colour'), lang))}</span>"
        "</div>"
        f"<div style='margin-top:4px;'>{html.escape(_line1(entry, lang))}</div>"
        f"<div style='margin-top:4px;color:#8aa0b8;'>{html.escape(_line2(entry))}</div>"
        f"<div style='margin-top:4px;'>{html.escape(_line3(entry, lang))}</div>"
        f"<div style='margin-top:6px;'>{full_analysis}</div>"
        "</div>"
    )


def render_tab(lang="en"):
    """The "Cyclical gems" tab body (item 6) - owner always sees it;
    public only when CYCLICAL_GEMS_PUBLIC = 1 (the page's own caller
    checks this via CYCLICAL_GEMS_PUBLIC/_is_owner() before even
    showing the tab, same gate shape as Temporary setback's own tab)."""
    import streamlit as st

    st.caption(_t("cyclical_gems.subtitle", lang))
    entries = passed_entries(lang)
    if not entries:
        st.caption(_t("cyclical_gems.empty", lang))
        st.caption(_t("cyclical_gems.disclaimer", lang))
        return
    st.markdown("".join(_entry_card_html(e, lang) for e in entries), unsafe_allow_html=True)
    st.caption(_t("cyclical_gems.disclaimer", lang))
