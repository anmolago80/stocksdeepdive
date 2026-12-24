"""
commodities_render.py

TASK 105 (Director-directed, 18 Dec 2026) - the Commodities tab's own
page: a 12-commodity overview grid and a per-commodity full view
(?c=<key>), matching the Director's own mock (commodities_mock.html)
using this site's existing dark-theme styling. app.py holds only the
page function (page_commodities()) and its sign-in-wall gate - every
other line of this feature's UI lives here.

Never calls Yahoo, a news fetcher, or the AI - every function below
only reads commodities_store.py (via commodities_engine.py's own
read-only helpers: price_stats(), producers_basket_series(),
resolve_driver_sources()). The nightly/weekly WRITE path lives
entirely in commodities_engine.py/scheduler_engine.py.

Switches (same {"1","true","yes","on"} truthy convention, same
"unset = owner only" semantics as top100_render.TOP100_PUBLIC):
  COMMODITIES_PUBLIC    - unset/false: the tab, its URL, and the
                          sitemap all treat it as owner-only (same gate
                          shape page_top100() already uses for TOP100_
                          PUBLIC). Evaluated once at import time, the
                          same precedent TOP100_PUBLIC itself uses -
                          this is a WHOLE-TAB visibility switch, not a
                          per-metric one like TASK 104's feature_switch
                          (which specifically needed live re-evaluation
                          because build_sections() caches for 24h per
                          ticker; nothing here is cached that way).
  COMMODITIES_AI_LIVE   - unset/false: no scheduled or early AI
                          commentary calls run at all (TASK 105B
                          Director fix, urgent: commodities_engine.
                          submit_commodities_batch() reads this SAME
                          env var itself, live at call time, via its
                          own ai_live() - the OWNER's Admin Dashboard
                          "Run commentary test" button is a separate,
                          explicit action and stays live regardless).
                          Also decides whether the PUBLIC page shows
                          the tailwind/headwind/summary text at all -
                          with it off, the public sees prices and
                          charts with NO empty boxes where that text
                          would go (see _render_commentary_block()'s
                          own handling of ai_live=False)."""
import os

import commodities_config as cc
import commodities_engine as ce
import commodities_store as store
import compounder_ui
import i18n


def _truthy(v):
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


COMMODITIES_PUBLIC = _truthy(os.environ.get("COMMODITIES_PUBLIC"))
COMMODITIES_AI_LIVE = _truthy(os.environ.get("COMMODITIES_AI_LIVE"))

_TAILWIND_COLOR = ("#17331f", "#6fe0a0")
_NEUTRAL_COLOR = ("#33290f", "#fbbf24")
_HEADWIND_COLOR = ("#3a1a22", "#fb9aa8")
_LABEL_COLORS = {"tailwind": _TAILWIND_COLOR, "neutral": _NEUTRAL_COLOR, "headwind": _HEADWIND_COLOR}


def _t(key, lang, **fmt):
    return i18n.t(f"commodities.{key}", lang, **fmt)


def _label_badge_html(label, lang, font_size="12.5px", padding="4px 11px", extra_style=""):
    """The Tailwind/Neutral/Headwind pill - empty string (no badge at
    all) when `label` is None (TASK 105 Director fix, 19 Dec 2026: a
    commodity with no confirmed label yet must show NO label, never a
    "Neutral" pill it was never actually given - see driver_engine.
    decide_label()'s own docstring)."""
    if label is None:
        return ""
    bg, fg = _LABEL_COLORS.get(label, _NEUTRAL_COLOR)
    return (f"<span style='font-size:{font_size};font-weight:700;border-radius:999px;"
            f"padding:{padding};{extra_style}background:{bg};color:{fg}'>{_t('label.' + label, lang)}</span>")


def _is_owner():
    """Deferred, fail-closed - same convention as compounder_ui.
    _cp_is_owner()/app.py's _is_owner_for_incremental_margin_test()."""
    try:
        import ai_gate
        import paywall_engine
        return bool(ai_gate.is_owner(paywall_engine.current_user_email()))
    except Exception:
        return False


_MINUS_SIGN = "\u2212"


def _pct_str(p):
    if p is None:
        return "n/a"
    sign = "+" if p >= 0 else _MINUS_SIGN
    return f"{sign}{abs(p) * 100:.1f}%"


def _pct_color(p):
    if p is None:
        return "#9db0c6"
    return "#4ade80" if p >= 0 else "#fb8a9a"


def _fmt_price(p):
    if p is None:
        return "n/a"
    return f"{p:,.0f}" if p >= 1000 else f"{p:.2f}"


# ----------------------------------------------------------------------
# "What changed this week" - recent label changes across every
# commodity, read straight from each one's own permanent history.
# ----------------------------------------------------------------------

def recent_label_changes(lang, now=None):
    import datetime
    now = now or datetime.datetime.now(datetime.timezone.utc)
    cutoff = (now - datetime.timedelta(days=7)).date().isoformat()
    out = []
    for commodity in cc.COMMODITIES:
        state = store.get_label_state(commodity["key"])
        history = state.get("history") or []
        if history and history[-1]["date"] >= cutoff:
            out.append({
                "name": commodity["name"], "label": history[-1]["label"],
                "date": history[-1]["date"],
            })
    return out


def _what_changed_html(lang, now=None):
    changes = recent_label_changes(lang, now=now)
    lines = [
        f"<h2 style='margin:0;font-size:16px'>{_t('what_changed_title', lang)}</h2>",
    ]
    if not changes:
        lines.append(f"<div style='font-size:14px;color:#c9d6e5'>{_t('what_changed_empty', lang)}</div>")
    else:
        for c in changes:
            fg = _LABEL_COLORS.get(c["label"], _NEUTRAL_COLOR)[1]
            label_text = _t(f"label.{c['label']}", lang)
            lines.append(
                f"<div style='font-size:14px;line-height:1.5;color:#c9d6e5'>"
                f"<b style='color:{fg}'>{c['name']}:</b> {label_text} ({c['date']})</div>"
            )
    body = "".join(lines)
    return (
        "<div style='background:#121f36;border:1px solid #1f3352;border-radius:14px;"
        "padding:16px 20px;display:flex;flex-direction:column;gap:10px'>" + body + "</div>"
    )


# ----------------------------------------------------------------------
# Overview cards.
# ----------------------------------------------------------------------

def _commodity_price_line_html(key, lang):
    stats = ce.price_stats(key)
    if not stats["available"]:
        text = (
            _t("price_not_available_stale", lang, date=stats["last_price_date"])
            if stats.get("reason") == "stale" else _t("price_not_available", lang)
        )
        return (
            f"<span style='font-size:16px;color:#9db0c6'>{text}</span>", None
        )
    price_html = (
        f"<span style='font-size:22px;font-weight:700'>{_fmt_price(stats['latest_price'])}</span>"
        f"<span style='font-size:13px;color:{_pct_color(stats['m1_pct'])}'>"
        f"{_t('one_month', lang)} {_pct_str(stats['m1_pct'])}</span>"
        f"<span style='font-size:13px;color:{_pct_color(stats['y1_pct'])}'>"
        f"{_t('one_year', lang)} {_pct_str(stats['y1_pct'])}</span>"
    )
    return price_html, stats


def _exposure_tickers_html(key):
    """The overview card's brief "Exposed:" chip. TASK 105E rework
    (Director-directed, 24 Dec 2026): "Card 'Exposed:' line shows the
    top 3 High-level names" - helps first (the common case), falling
    back to hurts for a commodity like coffee whose only confident
    exposure is on the hurts side. If a commodity has fewer than 3
    high-level entries (or none at all), falls back to whatever
    highest-level entries actually exist, rather than padding with
    medium/low or ever going blank."""
    exposure = ce.resolve_exposure(key)
    entries = (exposure.get("helps") or []) + (exposure.get("hurts") or [])
    high = [e for e in entries if e["level"] == "high"]
    pool = high if high else entries
    return ", ".join(e["ticker"] for e in pool[:3]) or "-"


def _commodity_card_html(key, lang):
    commodity = cc.COMMODITIES_BY_KEY[key]
    label_state = store.get_label_state(key)
    label = label_state.get("label")
    commentary = store.get_commentary(key)
    price_html, stats = _commodity_price_line_html(key, lang)

    proxy_html = ""
    if stats and stats.get("is_proxy") and stats.get("proxy_name"):
        proxy_html = (
            f"<div style='font-size:11.5px;color:#fbbf24'>"
            f"{_t('proxy_label', lang, name=stats['proxy_name'])}</div>"
        )

    tw_text = (commentary or {}).get("card_tailwind") if COMMODITIES_AI_LIVE or _is_owner() else None
    hw_text = (commentary or {}).get("card_headwind") if COMMODITIES_AI_LIVE or _is_owner() else None
    tw_hw_html = ""
    if tw_text or hw_text:
        tw_hw_html = (
            "<div style='display:grid;grid-template-columns:76px 1fr;gap:6px 10px;"
            "font-size:13.5px;line-height:1.45'>"
            f"<span style='color:#4ade80;font-weight:700'>{_t('label.tailwind', lang)}</span>"
            f"<span style='color:#d5dfeb'>{tw_text or ''}</span>"
            f"<span style='color:#fb8a9a;font-weight:700'>{_t('label.headwind', lang)}</span>"
            f"<span style='color:#d5dfeb'>{hw_text or ''}</span></div>"
        )

    return (
        f"<div style='background:#121f36;border:1px solid #1f3352;border-radius:14px;"
        f"padding:16px 18px;display:flex;flex-direction:column;gap:12px'>"
        f"<div style='display:flex;justify-content:space-between;gap:10px;align-items:flex-start'>"
        f"<div><h3 style='margin:0;font-size:18px'>{commodity['name']}</h3>"
        f"<div style='font-size:12.5px;color:#9db0c6'>{commodity['unit']}</div>{proxy_html}</div>"
        f"{_label_badge_html(label, lang, extra_style='white-space:nowrap;')}</div>"
        f"<div style='display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 14px;"
        f"font-family:ui-monospace,Menlo,monospace'>{price_html}</div>"
        f"{tw_hw_html}"
        f"<div style='margin-top:auto;border-top:1px solid #1f3352;padding-top:10px;"
        f"display:flex;justify-content:space-between;align-items:center;gap:10px'>"
        f"<span style='font-size:12.5px;color:#a3b5ca'>{_t('exposed_label', lang)} "
        f"<span style='font-family:ui-monospace,Menlo,monospace;color:#e6edf5'>"
        f"{_exposure_tickers_html(key)}</span></span>"
        f"<a href='?page=commodities&c={key}' style='font-size:13.5px;font-weight:700;"
        f"white-space:nowrap'>{_t('full_view_link', lang)}</a></div></div>"
    )


def _one_month_tiles_html(lang):
    tiles = []
    for commodity in cc.COMMODITIES:
        stats = ce.price_stats(commodity["key"])
        m1 = stats.get("m1_pct") if stats["available"] else None
        bg = (
            f"rgba(34,150,94,{min(0.75, 0.22 + m1 * 4):.2f})" if m1 is not None and m1 >= 0 else
            f"rgba(190,60,84,{min(0.75, 0.22 - m1 * 4):.2f})" if m1 is not None else "#1b2638"
        )
        tiles.append(
            f"<div style='background:{bg};border-radius:6px;padding:6px 8px;min-width:0'>"
            f"<div style='font-size:12px;color:#e6edf5;white-space:nowrap;overflow:hidden;"
            f"text-overflow:ellipsis'>{commodity['name']}</div>"
            f"<div style='font-size:13px;font-weight:700;font-family:ui-monospace,Menlo,monospace'>"
            f"{_pct_str(m1)}</div></div>"
        )
    return (
        "<div style='display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:6px'>"
        + "".join(tiles) + "</div>"
    )


def render_overview(lang="en"):
    import streamlit as st

    st.markdown(f"## {_t('title', lang)}")
    st.caption(_t("subtitle", lang))

    col1, col2 = st.columns(2)
    with col1:
        st.markdown(_what_changed_html(lang), unsafe_allow_html=True)
    with col2:
        st.markdown(
            f"<div style='background:#121f36;border:1px solid #1f3352;border-radius:14px;"
            f"padding:16px 20px;display:flex;flex-direction:column;gap:10px'>"
            f"<h2 style='margin:0;font-size:16px'>{_t('one_month_move_title', lang)}</h2>"
            f"{_one_month_tiles_html(lang)}</div>",
            unsafe_allow_html=True,
        )

    group_options = ["all"] + [g[0] for g in cc.GROUPS]
    group_labels = [_t(f"group.{g}", lang) for g in group_options]
    chosen = st.radio(_t("group.all", lang), group_options, format_func=lambda g: _t(f"group.{g}", lang),
                       horizontal=True, label_visibility="collapsed", key="commodities_group_filter")

    commodities_to_show = [c for c in cc.COMMODITIES if chosen == "all" or c["group"] == chosen]
    n_cols = 3
    for i in range(0, len(commodities_to_show), n_cols):
        row = commodities_to_show[i:i + n_cols]
        cols = st.columns(len(row))
        for col, commodity in zip(cols, row):
            with col:
                st.markdown(_commodity_card_html(commodity["key"], lang), unsafe_allow_html=True)

    st.caption(_t("footer_note", lang))


# ----------------------------------------------------------------------
# Full view.
# ----------------------------------------------------------------------

def _driver_mark(driver):
    """"new"/"stronger"/"weaker"/"unchanged" - purely cosmetic, derived
    from comparing refresh_support_count to 1 (a driver on its very
    first refresh is "new"); real strength-CHANGE marks need the
    change log, which _driver_box_html() reads directly instead of
    calling this for that case."""
    return "new" if driver.get("refresh_support_count", 1) <= 1 else "unchanged"


def _driver_box_html(key, direction, lang):
    drivers = [d for d in store.get_drivers(key) if d["direction"] == direction]
    title_key = "tailwinds_title" if direction == "tailwind" else "headwinds_title"
    color = "#6fe0a0" if direction == "tailwind" else "#fb9aa8"
    rows = []
    for d in drivers:
        mark = _t(f"driver_mark.{_driver_mark(d)}", lang)
        type_label = _t(f"driver_type.{d['type']}", lang)
        strength_label = _t(f"strength.{d['strength']}", lang)
        sources = ce.resolve_driver_sources(key, d)
        source_html = _t("source_and_date", lang)
        if sources:
            links = []
            for s in sources:
                text = f"{s['date']} - {s['title']}"
                links.append(f"<a href='{s['link']}'>{text}</a>" if s.get("link") else text)
            source_html = "; ".join(links)
        rows.append(
            f"<div style='display:flex;flex-direction:column;gap:4px;padding:12px 0;"
            f"border-top:1px solid #1f3352'>"
            f"<div style='display:flex;justify-content:space-between;gap:10px'>"
            f"<b style='font-size:15px'>{d['title']}</b>"
            f"<span style='font-size:12.5px;color:#a3b5ca;white-space:nowrap'>"
            f"{strength_label} &middot; {mark} &middot; {type_label}</span></div>"
            f"<div style='font-size:14px;line-height:1.5;color:#d5dfeb'>{d['sentence']}</div>"
            f"<div style='font-size:12.5px;color:#9db0c6'>{source_html}</div></div>"
        )
    if not rows:
        rows = [f"<div style='font-size:14px;color:#9db0c6;padding:12px 0'>-</div>"]
    return (
        f"<div style='background:#121f36;border:1px solid #1f3352;border-radius:14px;padding:18px 20px'>"
        f"<h2 style='margin:0 0 10px;font-size:18px;color:{color}'>{_t(title_key, lang)}</h2>"
        + "".join(rows) + "</div>"
    )


_EXPOSURE_PAGE_SIZE = 10

_LEVEL_BADGE_COLORS = {"high": "#f87171", "medium": "#fbbf24", "low": "#9db0c6"}


def _exposure_level_badge_html(level, lang):
    color = _LEVEL_BADGE_COLORS.get(level, "#9db0c6")
    label = _t(f"exposure_level.{level}", lang)
    return (
        f"<span style='font-size:11px;font-weight:700;letter-spacing:.02em;text-transform:uppercase;"
        f"color:{color};border:1px solid {color};border-radius:6px;padding:1px 6px'>{label}</span>"
    )


def _exposure_box_html(key, side, lang, show_all=False):
    """TASK 105E rework (Director-directed, 24 Dec 2026): entries are
    now ce.resolve_exposure()'s own combined named+industry result,
    already sorted high -> medium -> low. Shows the top _EXPOSURE_
    PAGE_SIZE by default; `show_all=True` (set by the real st.button
    at this function's own call site, via st.session_state - never
    computed in here, since this function stays a pure HTML-string
    builder like every other *_html() helper in this file) renders
    every entry instead."""
    entries = ce.resolve_exposure(key).get(side) or []
    title_key = "who_helps_title" if side == "helps" else "who_hurts_title"
    visible = entries if show_all else entries[:_EXPOSURE_PAGE_SIZE]
    rows = []
    for e in visible:
        rows.append(
            "<div style='display:flex;flex-direction:column;gap:3px;padding:11px 0;"
            "border-top:1px solid #1f3352'>"
            "<div style='display:flex;flex-wrap:wrap;gap:4px 10px;align-items:baseline'>"
            f"<span style='font-family:ui-monospace,Menlo,monospace;font-weight:700;color:#5ed3f0'>"
            f"{e['ticker']}</span><span style='font-size:13px;color:#a3b5ca'>{e['name']}</span>"
            f"{_exposure_level_badge_html(e['level'], lang)}</div>"
            f"<div style='font-size:14px;line-height:1.45;color:#d5dfeb'>{e['reason']}</div></div>"
        )
    if not rows:
        rows = [f"<div style='font-size:14px;color:#9db0c6;padding:11px 0'>{_t('no_exposure_in_universe', lang)}</div>"]
    return (
        f"<div style='background:#121f36;border:1px solid #1f3352;border-radius:14px;padding:18px 20px'>"
        f"<h2 style='margin:0 0 10px;font-size:18px'>{_t(title_key, lang)}</h2>"
        + "".join(rows) + "</div>"
    )


def _past_calls_html(key, lang):
    state = store.get_label_state(key)
    history = state.get("history") or []
    chips = "".join(
        f"<span style='background:#0f1a2e;border:1px solid #1f3352;border-radius:10px;"
        f"padding:10px 13px;font-size:14px'>{_t('label.' + h['label'], lang)}, {h['date']}</span>"
        for h in history
    )
    if not chips:
        chips = f"<span style='font-size:14px;color:#9db0c6'>{_t('past_calls_empty', lang)}</span>"
    return (
        f"<div style='background:#121f36;border:1px solid #1f3352;border-radius:14px;padding:18px 20px'>"
        f"<h2 style='margin:0 0 10px;font-size:18px'>{_t('past_calls_title', lang)}</h2>"
        f"<div style='display:flex;flex-wrap:wrap;gap:10px'>{chips}</div>"
        f"<p style='margin:10px 0 0;font-size:13.5px;color:#a3b5ca;line-height:1.5'>"
        f"{_t('past_calls_note', lang)}</p></div>"
    )


def render_full_view(key, lang="en"):
    import streamlit as st

    commodity = cc.COMMODITIES_BY_KEY.get(key)
    if commodity is None:
        st.warning(_t("unavailable_title", lang))
        return

    if st.button("\u2190 " + _t("back_to_all", lang), key="commodities_back"):
        st.query_params.clear()
        st.rerun()

    label_state = store.get_label_state(key)
    label = label_state.get("label")
    st.markdown(
        f"<div style='display:flex;flex-wrap:wrap;align-items:center;gap:12px'>"
        f"<h1 style='margin:0;font-size:30px'>{commodity['name']}</h1>"
        f"{_label_badge_html(label, lang, font_size='13px', padding='5px 13px')}</div>",
        unsafe_allow_html=True,
    )

    stats = ce.price_stats(key)
    if not stats["available"]:
        # TASK 105C (Director-directed, 24 Dec 2026): a stale price (real
        # data on file, just too old) still shows the chart below - its
        # own line already stops at the real last-fetched date, never
        # fabricated further, which is exactly the honest signal that
        # caught this bug in the first place (see the owner's own live-
        # evidence screenshot: the chart line's gap, not the numbers,
        # is what showed something was wrong). Only the numeric tiles
        # (price/1-month/1-year/range) are suppressed - those would be
        # comparing a months-old price against itself, not a real move.
        text = (
            _t("price_not_available_stale", lang, date=stats["last_price_date"])
            if stats.get("reason") == "stale" else _t("price_not_available", lang)
        )
        st.warning(text)
        _render_price_chart(key, commodity, lang)
    else:
        aud = ce.aud_price(stats["latest_price"])
        tiles = [
            (commodity["unit"], _fmt_price(stats["latest_price"])),
            ("A$", f"{aud:,.2f}" if aud is not None else "n/a"),
            (_t("one_month", lang), _pct_str(stats["m1_pct"])),
            (_t("one_year", lang), _pct_str(stats["y1_pct"])),
            (_t("ten_year_range", lang),
             f"{stats['range_position_pct'] * 100:.0f}%" if stats["range_position_pct"] is not None else "n/a"),
        ]
        tiles_html = "".join(
            f"<div style='background:#0f1a2e;border:1px solid #1f3352;border-radius:10px;padding:10px 13px'>"
            f"<div style='font-size:12.5px;color:#9db0c6'>{label_txt}</div>"
            f"<div style='font-family:ui-monospace,Menlo,monospace;font-size:17px;font-weight:700;"
            f"margin-top:3px'>{val}</div></div>"
            for label_txt, val in tiles
        )
        st.markdown(
            f"<div style='display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));"
            f"gap:10px'>{tiles_html}</div>", unsafe_allow_html=True,
        )
        if stats.get("is_proxy") and stats.get("proxy_name"):
            st.caption(_t("proxy_label", lang, name=stats["proxy_name"]))

        _render_price_chart(key, commodity, lang)

    commentary = store.get_commentary(key)
    if commentary and (COMMODITIES_AI_LIVE or _is_owner()):
        st.markdown(
            f"<div style='background:#121f36;border:1px solid #1f3352;border-radius:14px;"
            f"padding:18px 20px'><h2 style='margin:0 0 10px;font-size:18px'>"
            f"{_t('view_in_short_title', lang)}</h2>"
            f"<p style='margin:0;font-size:15.5px;line-height:1.6;color:#d5dfeb;max-width:900px'>"
            f"{commentary['summary']}</p></div>", unsafe_allow_html=True,
        )
    elif not COMMODITIES_AI_LIVE and not _is_owner():
        pass  # AI off for the public: no empty box at all, per spec.

    col1, col2 = st.columns(2)
    with col1:
        st.markdown(_driver_box_html(key, "tailwind", lang), unsafe_allow_html=True)
    with col2:
        st.markdown(_driver_box_html(key, "headwind", lang), unsafe_allow_html=True)

    # TASK 105E rework (Director-directed, 24 Dec 2026): "top 10 with
    # 'Show all (N)'" - same st.session_state-backed button pattern
    # top100_render.py's own quality-on-sale "Show all" already uses
    # (a real st.button, never embedded in the HTML string itself).
    resolved_exposure = ce.resolve_exposure(key)
    col3, col4 = st.columns(2)
    for col, side in ((col3, "helps"), (col4, "hurts")):
        with col:
            show_all_key = f"commodities_exposure_show_all_{key}_{side}"
            show_all = bool(st.session_state.get(show_all_key, False))
            st.markdown(_exposure_box_html(key, side, lang, show_all=show_all), unsafe_allow_html=True)
            total = len(resolved_exposure.get(side) or [])
            if not show_all and total > _EXPOSURE_PAGE_SIZE:
                if st.button(_t("exposure_show_all_button", lang, count=total), key=f"{show_all_key}_btn"):
                    st.session_state[show_all_key] = True

    if commentary and (COMMODITIES_AI_LIVE or _is_owner()) and commentary.get("what_would_change"):
        items = "".join(f"<li>{w}</li>" for w in commentary["what_would_change"])
        st.markdown(
            f"<div style='background:#121f36;border:1px solid #1f3352;border-radius:14px;"
            f"padding:18px 20px'><h2 style='margin:0 0 10px;font-size:18px'>"
            f"{_t('what_would_change_title', lang)}</h2>"
            f"<ul style='margin:0;padding-left:20px;font-size:15px;line-height:1.7;color:#d5dfeb'>"
            f"{items}</ul></div>", unsafe_allow_html=True,
        )

    st.markdown(_past_calls_html(key, lang), unsafe_allow_html=True)


def _render_price_chart(key, commodity, lang):
    import streamlit as st
    import plotly.graph_objects as go

    row = store.get_prices(key)
    dates, prices = (row or {}).get("weekly_dates") or [], (row or {}).get("weekly_prices") or []
    if not dates or not prices:
        return
    base = prices[0] or 1.0
    indexed_price = [p / base * 100.0 for p in prices]

    basket = ce.producers_basket_series(key)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=dates, y=indexed_price, mode="lines", name=commodity["name"],
                              line=dict(color="#2dd4bf", width=2.5)))
    if basket["dates"]:
        fig.add_trace(go.Scatter(x=basket["dates"], y=basket["values"], mode="lines",
                                  name=_t("chart_legend_producers", lang, name=commodity["name"]),
                                  line=dict(color="#fbbf24", width=2, dash="dash")))
    fig.update_layout(
        template="plotly_dark", height=320, margin=dict(l=10, r=10, t=30, b=10),
        paper_bgcolor="#0b1220", plot_bgcolor="#0b1220",
        title=_t("price_and_producers_title", lang),
        legend=dict(orientation="h", y=-0.2),
    )
    compounder_ui.sdd_plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})
