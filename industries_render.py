"""
industries_render.py

TASK 107 (Director-directed, 19 Dec 2026) - the Industries tab's own
page: a filterable card grid, an all-universes table, and a per-
industry/universe full view, following industries_mock.html's own
layout (never its sample text/prices/labels) and reusing commodities_
render.py's own HTML/CSS conventions for visual consistency with the
rest of the site. app.py holds only the page function (page_
industries()) and its sign-in-wall gate - every other line of this
feature's UI lives here.

Never calls Yahoo, a news fetcher, or the AI - every function below
only reads industries_store.py (directly, or via industries_engine.py's
own pure helpers for display-only recomputation like a chart's moving
average). The nightly/weekly WRITE path lives entirely in industries_
job.py/industries_ai_engine.py/scheduler_engine.py.

Switches (same {"1","true","yes","on"} truthy convention as
commodities_render.COMMODITIES_PUBLIC/COMMODITIES_AI_LIVE):
  INDUSTRIES_PUBLIC   - unset/false: the tab, its URL, and the sitemap
                        all treat it as owner-only.
  INDUSTRIES_AI_LIVE  - unset/false: the public sees labels/charts
                        with NO explanation text and no empty boxes
                        where that text would go; the owner still sees
                        it immediately after review.
"""
import datetime
import os

import industries_config as ic
import industries_engine as ie
import industries_store
import i18n


def _truthy(v):
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


INDUSTRIES_PUBLIC = _truthy(os.environ.get("INDUSTRIES_PUBLIC"))
INDUSTRIES_AI_LIVE = _truthy(os.environ.get("INDUSTRIES_AI_LIVE"))

_BULL_COLOR = ("#17331f", "#6fe0a0")
_NEUTRAL_COLOR = ("#33290f", "#fbbf24")
_BEAR_COLOR = ("#3a1a22", "#fb9aa8")
_DIRECTION_COLORS = {"bull": _BULL_COLOR, "neutral": _NEUTRAL_COLOR, "bear": _BEAR_COLOR}

# Cards sort long-bull -> long-bear; no-label industries collapse to
# the end (spec's own "no-label industries in collapsed list at end").
_PHASE_ORDER = {"Long bull": 0, "Short bull": 1, "Neutral": 2, "Short bear": 3, "Long bear": 4}


def _t(key, lang, **fmt):
    return i18n.t(f"industries.{key}", lang, **fmt)


_MIN_COMPANIES_TO_SHOW = 5
# TASK 107B (25 Dec 2026) - the Director's own drop rule: an industry
# with fewer than 5 companies across every universe combined never
# shows on the PUBLIC page (the detail view behind a direct ?i=/?u=
# link is unchanged - see this module's own module docstring and the
# Director's own instruction 5, "Industry detail view unchanged").
# Matches industries_engine.MIN_COMPANIES (the same "at least 5"
# number a real label itself already requires) - kept as a separate
# constant here rather than importing it, since this module's own
# "no live call, store-only" docstring already treats industries_
# engine.py as a pure-math import, never a config source.


def _active_industries():
    """ic.INDUSTRIES filtered to the ones with >=5 companies across
    every universe combined (industries_store.get_company_counts(),
    persisted by industries_job.run_weekly_label_job() - never
    recomputed live here). An industry with NO saved count yet (no
    weekly run has ever completed) is shown by default - the Director's
    own drop rule only ever HIDES a real <5 count, it never hides an
    industry just because the count isn't known yet (e.g. right after
    this task's own first deploy, before the first weekly run)."""
    counts = industries_store.get_company_counts()
    return [i for i in ic.INDUSTRIES if counts.get(i["key"], _MIN_COMPANIES_TO_SHOW) >= _MIN_COMPANIES_TO_SHOW]


def _is_owner():
    try:
        import ai_gate
        import paywall_engine
        return bool(ai_gate.is_owner(paywall_engine.current_user_email()))
    except Exception:
        return False


def _label_key(label):
    """"long_bull"/"short_bull"/"long_bear"/"short_bear"/"neutral" for
    an i18n lookup - a label this module's own LABEL constants never
    carry is treated as neutral rather than crashing on a KeyError."""
    if not label:
        return "neutral"
    return label.lower().replace(" ", "_")


def _label_badge_html(label, lang, font_size="12.5px", padding="4px 11px", extra_style=""):
    """Empty string (no badge at all) when `label` is None - an
    industry/universe cell with too few companies or not enough
    history shows no badge, never a fabricated 'Neutral' pill."""
    if not label:
        return ""
    direction = ie.label_direction(label)
    bg, fg = _DIRECTION_COLORS.get(direction, _NEUTRAL_COLOR)
    return (f"<span style='font-size:{font_size};font-weight:700;border-radius:999px;"
            f"padding:{padding};{extra_style}background:{bg};color:{fg}'>"
            f"{_t('label.' + _label_key(label), lang)}</span>")


def _no_label_text(reason, lang):
    return _t("reason.too_few_companies" if reason == "too_few_companies" else "reason.not_enough_history", lang)


def _duration_text(result, lang):
    """"since <date>" or the spec's own 'at least N months' wording
    for a phase already running when the data window starts."""
    if not result or not result.get("start_date"):
        return ""
    weeks = result.get("weeks") or 0
    months = max(1, round(weeks / 4.33))
    if result.get("approx"):
        return _t("since_at_least", lang, months=months)
    return _t("since_date", lang, date=result["start_date"].isoformat()
               if hasattr(result["start_date"], "isoformat") else result["start_date"])


def _pct_str(p):
    if p is None:
        return "n/a"
    sign = "+" if p >= 0 else "\u2212"
    return f"{sign}{abs(p):.1f}%"


# ----------------------------------------------------------------------
# Mini/full charts - level + 40-week average, bull/bear shading from
# the already-stored per-week `state` (no recomputation of the label
# engine itself, only a light display-only rolling average overlay).
# ----------------------------------------------------------------------

def _rolling_avg(values, window):
    out = []
    for i in range(len(values)):
        lo = max(0, i - window + 1)
        chunk = values[lo:i + 1]
        out.append(sum(chunk) / len(chunk) if chunk else None)
    return out


def _state_bg_color(state):
    if state == "up":
        return "rgba(34,150,94,0.12)"
    if state == "down":
        return "rgba(190,60,84,0.12)"
    return None


def _phase_chart(industry_key, universe, lang, weeks_back=156, height=150):
    import plotly.graph_objects as go

    points = industries_store.get_line_history(industry_key, universe)
    if not points:
        return None
    points = points[-weeks_back:]
    dates = [p["date"] for p in points]
    levels = [p["level"] for p in points]
    ma40 = _rolling_avg(levels, 40)

    fig = go.Figure()
    # Shade contiguous runs of the same raw weekly state.
    run_start = 0
    for i in range(1, len(points) + 1):
        if i == len(points) or points[i]["state"] != points[run_start]["state"]:
            color = _state_bg_color(points[run_start]["state"])
            if color:
                fig.add_vrect(x0=dates[run_start], x1=dates[i - 1], fillcolor=color, line_width=0)
            run_start = i

    fig.add_trace(go.Scatter(x=dates, y=levels, mode="lines", name=_t("chart_legend_line", lang),
                              line=dict(color="#5ed3f0", width=2.2)))
    fig.add_trace(go.Scatter(x=dates, y=ma40, mode="lines", name=_t("chart_legend_average", lang),
                              line=dict(color="#fbbf24", width=1.6, dash="dash")))
    fig.update_layout(
        template="plotly_dark", height=height, margin=dict(l=10, r=10, t=10, b=10),
        paper_bgcolor="#0b1220", plot_bgcolor="#0b1220", showlegend=height > 200,
        legend=dict(orientation="h", y=-0.2),
    )
    return fig


# ----------------------------------------------------------------------
# "What changed" - recent label changes across every industry/universe.
# ----------------------------------------------------------------------

def recent_label_changes(lang, now=None, days=14):
    now = now or datetime.datetime.now(datetime.timezone.utc)
    cutoff = (now - datetime.timedelta(days=days)).date().isoformat()
    out = []
    for industry_key, industry in ic.INDUSTRIES_BY_KEY.items():
        for universe in ic.UNIVERSES:
            for entry in industries_store.get_label_log(industry_key, universe):
                week_ending = entry.get("week_ending")
                week_str = week_ending.isoformat() if hasattr(week_ending, "isoformat") else week_ending
                if week_str and week_str >= cutoff:
                    out.append({
                        "industry_name": industry["name"], "universe": universe,
                        "event_type": entry["event_type"], "direction": entry["direction"],
                        "date": week_str,
                    })
    out.sort(key=lambda e: e["date"], reverse=True)
    return out


def _what_changed_html(lang, now=None):
    changes = recent_label_changes(lang, now=now)
    lines = [f"<h2 style='margin:0;font-size:16px'>{_t('what_changed_title', lang)}</h2>"]
    if not changes:
        lines.append(f"<div style='font-size:14px;color:#c9d6e5'>{_t('what_changed_empty', lang)}</div>")
    else:
        for c in changes[:12]:
            bg, fg = _DIRECTION_COLORS.get(c["direction"], _NEUTRAL_COLOR)
            verb = _t("event.start" if c["event_type"] == "start" else "event.end", lang)
            universe_name = ic.UNIVERSE_LABELS.get(c["universe"], c["universe"])
            lines.append(
                f"<div style='font-size:14px;line-height:1.5;color:#c9d6e5'>"
                f"<b style='color:{fg}'>{c['industry_name']} ({universe_name}):</b> {verb} ({c['date']})</div>"
            )
    body = "".join(lines)
    return (
        "<div style='background:#121f36;border:1px solid #1f3352;border-radius:14px;"
        "padding:16px 20px;display:flex;flex-direction:column;gap:10px'>" + body + "</div>"
    )


# ----------------------------------------------------------------------
# Cards view.
# ----------------------------------------------------------------------

def _summary_counts(universe):
    counts = {"long_bull": 0, "short_bull": 0, "neutral": 0, "short_bear": 0, "long_bear": 0, "no_label": 0}
    for industry in _active_industries():
        industry_key = industry["key"]
        result = industries_store.get_industry_result(industry_key, universe)
        if not result or not result.get("label"):
            counts["no_label"] += 1
            continue
        counts[_label_key(result["label"])] += 1
    return counts


def _summary_boxes_html(universe, lang):
    counts = _summary_counts(universe)
    order = ["long_bull", "short_bull", "neutral", "short_bear", "long_bear", "no_label"]
    tiles = []
    for key in order:
        color = _DIRECTION_COLORS.get(
            {"long_bull": "bull", "short_bull": "bull", "short_bear": "bear", "long_bear": "bear"}.get(key, "neutral"),
            _NEUTRAL_COLOR,
        )[1]
        tiles.append(
            f"<div style='background:#0f1a2e;border:1px solid #1f3352;border-radius:10px;padding:10px 13px'>"
            f"<div style='font-size:12.5px;color:#9db0c6'>{_t('phase.' + key, lang)}</div>"
            f"<div style='font-family:ui-monospace,Menlo,monospace;font-size:19px;font-weight:700;"
            f"color:{color};margin-top:3px'>{counts[key]}</div></div>"
        )
    return (
        "<div style='display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:8px'>"
        + "".join(tiles) + "</div>"
    )


def _strongest_driver_for(drivers, universe, direction):
    """The strongest driver of `direction` that applies to `universe`
    (an explicit list naming it, or "all") - spec's own "if the main
    driver doesn't apply to the selected universe, show the strongest
    driver that does, else hide the line" rule. `drivers` is already
    sorted strongest-first by the caller."""
    for d in drivers:
        if d["direction"] != direction:
            continue
        universes = d.get("universes", "all")
        if universes == "all" or universe in universes:
            return d
    return None


_STRENGTH_ORDER = {"strong": 0, "medium": 1, "weak": 2}


def _sorted_drivers(industry_key):
    drivers = industries_store.get_drivers(industry_key)
    return sorted(drivers, key=lambda d: _STRENGTH_ORDER.get(d.get("strength"), 9))


def _industry_card_html(industry_key, universe, lang):
    industry = ic.INDUSTRIES_BY_KEY[industry_key]
    result = industries_store.get_industry_result(industry_key, universe)
    label = result.get("label") if result else None

    body_html = ""
    if not label:
        reason = (result or {}).get("reason") or "too_few_companies"
        body_html = f"<div style='font-size:13.5px;color:#9db0c6'>{_no_label_text(reason, lang)}</div>"
    else:
        duration = _duration_text(result, lang)
        change = _pct_str(result.get("pct_change_since_began"))
        uptrend = result.get("pct_uptrend")
        uptrend_text = f"{uptrend:.0f}%" if uptrend is not None else "n/a"
        body_html = (
            f"<div style='font-size:13px;color:#a3b5ca'>{duration}</div>"
            f"<div style='display:flex;gap:16px;font-family:ui-monospace,Menlo,monospace;font-size:14px'>"
            f"<span>{_t('change_since_began', lang)} {change}</span>"
            f"<span>{_t('pct_uptrend', lang)} {uptrend_text}</span></div>"
        )

    drivers = _sorted_drivers(industry_key)
    tailwind = _strongest_driver_for(drivers, universe, "tailwind")
    headwind = _strongest_driver_for(drivers, universe, "headwind")
    note_html = ""
    if (tailwind or headwind) and (INDUSTRIES_AI_LIVE or _is_owner()):
        note_html = (
            "<div style='display:grid;grid-template-columns:76px 1fr;gap:4px 10px;font-size:13px;"
            "line-height:1.4;margin-top:6px'>"
            + (f"<span style='color:#4ade80;font-weight:700'>{_t('tailwind', lang)}</span>"
               f"<span style='color:#d5dfeb'>{tailwind['sentence']}</span>" if tailwind else "")
            + (f"<span style='color:#fb8a9a;font-weight:700'>{_t('headwind', lang)}</span>"
               f"<span style='color:#d5dfeb'>{headwind['sentence']}</span>" if headwind else "")
            + "</div>"
        )
    updated_html = ""
    if result and result.get("computed_at"):
        updated_html = f"<div style='font-size:11.5px;color:#7a8ba3;margin-top:6px'>{_t('updated', lang)} {str(result['computed_at'])[:10]}</div>"

    return (
        f"<div style='background:#121f36;border:1px solid #1f3352;border-radius:14px;"
        f"padding:16px 18px;display:flex;flex-direction:column;gap:10px'>"
        f"<div style='display:flex;justify-content:space-between;gap:10px;align-items:flex-start'>"
        f"<div><h3 style='margin:0;font-size:17px'>{industry['name']}</h3></div>"
        f"{_label_badge_html(label, lang, extra_style='white-space:nowrap;')}</div>"
        f"{body_html}{note_html}{updated_html}"
        f"<a href='?page=industries&i={industry_key}&u={universe}' style='font-size:13px;font-weight:700;"
        f"margin-top:auto'>{_t('full_view_link', lang)}</a></div>"
    )


def _filtered_industries(group, search_text):
    """The card grid's own filter logic (group "all"/<key> + a plain
    case-insensitive substring match on the industry name), factored
    out of render_cards_view() so it's unit-testable without a real
    Streamlit session. Always starts from _active_industries() - a
    dropped (<5-company) industry never shows here regardless of
    filter/search."""
    search_text = (search_text or "").strip().lower()
    return [
        i for i in _active_industries()
        if (group == "all" or i["group"] == group)
        and (not search_text or search_text in i["name"].lower())
    ]


def render_cards_view(lang="en"):
    import streamlit as st

    st.markdown(f"## {_t('title', lang)}")
    st.caption(_t("subtitle", lang))

    col1, col2 = st.columns([1, 1])
    with col1:
        universe = st.selectbox(
            _t("universe_filter_label", lang), ic.UNIVERSES,
            format_func=lambda u: ic.UNIVERSE_LABELS.get(u, u),
            key="industries_universe_filter",
        )
    with col2:
        group_options = ["all"] + [g[0] for g in ic.GROUPS]
        group = st.selectbox(
            _t("group_filter_label", lang), group_options,
            format_func=lambda g: _t("group.all", lang) if g == "all" else ic.GROUP_LABELS.get(g, g),
            key="industries_group_filter",
        )
    # TASK 107B (25 Dec 2026) - item 5: a plain, live-as-you-type search
    # box alongside the "All" + per-group filter above, matching by
    # industry name (case-insensitive substring) - this site has no
    # existing live-filter search box to mirror the UX of (every other
    # st.text_input "search" on the site is the header's own ticker-
    # lookup-and-navigate box, a different interaction entirely - see
    # this task's own handback report).
    search_text = st.text_input(
        _t("search_label", lang), placeholder=_t("search_placeholder", lang),
        key="industries_search",
    ).strip().lower()

    st.markdown(_summary_boxes_html(universe, lang), unsafe_allow_html=True)
    st.markdown(_what_changed_html(lang), unsafe_allow_html=True)

    industries_to_show = _filtered_industries(group, search_text)
    labeled, unlabeled = [], []
    for industry in industries_to_show:
        result = industries_store.get_industry_result(industry["key"], universe)
        if result and result.get("label"):
            labeled.append((industry, result))
        else:
            unlabeled.append(industry)
    labeled.sort(key=lambda pair: _PHASE_ORDER.get(pair[1]["label"], 9))

    n_cols = 3
    ordered_keys = [industry["key"] for industry, _ in labeled]
    for i in range(0, len(ordered_keys), n_cols):
        row = ordered_keys[i:i + n_cols]
        cols = st.columns(len(row))
        for col, key in zip(cols, row):
            with col:
                st.markdown(_industry_card_html(key, universe, lang), unsafe_allow_html=True)

    if unlabeled:
        with st.expander(_t("no_label_section_title", lang, n=len(unlabeled))):
            for industry in unlabeled:
                st.markdown(_industry_card_html(industry["key"], universe, lang), unsafe_allow_html=True)

    st.caption(_t("footer_note", lang))


# ----------------------------------------------------------------------
# All-universes view.
# ----------------------------------------------------------------------

def render_all_universes_view(lang="en"):
    import streamlit as st

    st.markdown(f"## {_t('all_universes_title', lang)}")
    header_cells = "".join(
        f"<th style='position:sticky;top:0;background:#0b1220;padding:8px 10px;font-size:12.5px;"
        f"color:#9db0c6;text-align:left;white-space:nowrap'>{ic.UNIVERSE_LABELS.get(u, u)}</th>"
        for u in ic.UNIVERSES
    )
    rows_html = []
    for industry in _active_industries():
        cells = []
        for universe in ic.UNIVERSES:
            result = industries_store.get_industry_result(industry["key"], universe)
            label = result.get("label") if result else None
            cells.append(f"<td style='padding:7px 10px'>{_label_badge_html(label, lang) or '-'}</td>")
        rows_html.append(
            "<tr style='border-top:1px solid #1f3352'>"
            f"<td style='position:sticky;left:0;background:#121f36;padding:7px 10px;font-size:13.5px;"
            f"font-weight:600;white-space:nowrap'>{industry['name']}</td>" + "".join(cells) + "</tr>"
        )
    table_html = (
        "<div style='overflow-x:auto;max-width:100%'>"
        "<table style='border-collapse:collapse;width:100%'>"
        f"<thead><tr><th style='position:sticky;left:0;top:0;background:#0b1220;padding:8px 10px'></th>"
        f"{header_cells}</tr></thead><tbody>" + "".join(rows_html) + "</tbody></table></div>"
    )
    st.markdown(table_html, unsafe_allow_html=True)
    st.caption(_t("footer_note", lang))


# ----------------------------------------------------------------------
# Full view.
# ----------------------------------------------------------------------

def _driver_box_html(industry_key, direction, universe, lang):
    drivers = [d for d in _sorted_drivers(industry_key) if d["direction"] == direction]
    title_key = "tailwinds_title" if direction == "tailwind" else "headwinds_title"
    color = "#6fe0a0" if direction == "tailwind" else "#fb9aa8"
    rows = []
    for d in drivers:
        type_label = _t(f"driver_type.{d['type']}", lang)
        strength_label = _t(f"strength.{d['strength']}", lang)
        universes = d.get("universes", "all")
        applies = universes == "all" or universe in universes
        if not applies:
            continue
        sources = []
        try:
            import industries_ai_engine as iae
            sources = iae.resolve_driver_sources(industry_key, d)
        except Exception:
            sources = []
        source_html = _t("source_and_date", lang)
        if sources:
            links = []
            for s in sources:
                text = f"{s['date']} - {s['title']}"
                links.append(f"<a href='{s['link']}'>{text}</a>" if s.get("link") else text)
            source_html = "; ".join(links)
        rows.append(
            "<div style='display:flex;flex-direction:column;gap:4px;padding:12px 0;"
            "border-top:1px solid #1f3352'>"
            f"<div style='display:flex;justify-content:space-between;gap:10px'>"
            f"<b style='font-size:15px'>{d['title']}</b>"
            f"<span style='font-size:12.5px;color:#a3b5ca;white-space:nowrap'>"
            f"{strength_label} &middot; {type_label}</span></div>"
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


def _companies_table_html(industry_key, universe, lang):
    import top100_store

    members = industries_store.get_membership(industry_key, universe)
    if not members:
        return f"<div style='font-size:14px;color:#9db0c6'>{_t('no_companies', lang)}</div>"

    try:
        top200_tickers = {row["ticker"] for row in top100_store.current_pool()}
    except Exception:
        top200_tickers = set()
    try:
        qos_tickers = top100_store.current_qos_pool_tickers()
    except Exception:
        qos_tickers = set()

    def _change_52w(ticker):
        closes = industries_store.get_weekly_closes(ticker)
        if len(closes) < 2:
            return None
        return (closes[-1][1] / closes[0][1] - 1.0) * 100.0 if closes[0][1] else None

    enriched = [dict(m, change_52w=_change_52w(m["ticker"]), is_top200=m["ticker"] in top200_tickers)
                for m in members]
    top200_rows = [m for m in enriched if m["is_top200"]]
    others = sorted((m for m in enriched if not m["is_top200"] and m["change_52w"] is not None),
                     key=lambda m: m["change_52w"])
    strongest = sorted(others, key=lambda m: -m["change_52w"])[:5]
    weakest = others[:5]
    shown = top200_rows + [m for m in strongest + weakest if m not in top200_rows]
    seen = set()
    deduped = []
    for m in shown:
        if m["ticker"] in seen:
            continue
        seen.add(m["ticker"])
        deduped.append(m)

    rows = []
    for m in deduped:
        change_html = _pct_str(m["change_52w"]) if m["change_52w"] is not None else "n/a"
        rows.append(
            "<tr style='border-top:1px solid #1f3352'>"
            f"<td style='padding:6px 10px;font-family:ui-monospace,Menlo,monospace;color:#5ed3f0'>"
            f"<a href='?page=deep_dive&ticker={m['ticker']}'>{m['ticker']}</a></td>"
            f"<td style='padding:6px 10px;font-size:13.5px'>{m.get('company_name') or ''}</td>"
            f"<td style='padding:6px 10px;font-family:ui-monospace,Menlo,monospace;font-size:13px'>{change_html}</td>"
            f"<td style='padding:6px 10px;font-size:13px'>{m.get('mos_pct') if m.get('mos_pct') is not None else 'n/a'}</td>"
            f"<td style='padding:6px 10px;font-size:13px'>{m.get('quality') if m.get('quality') is not None else 'n/a'}</td>"
            "</tr>"
        )
    bear_quality_html = ""
    result = industries_store.get_industry_result(industry_key, universe)
    if result and result.get("label") in ("Short bear", "Long bear"):
        quality_members = [m for m in enriched if m["ticker"] in top200_tickers or m["ticker"] in qos_tickers]
        if quality_members:
            chips = ", ".join(m["ticker"] for m in quality_members)
            bear_quality_html = (
                f"<div style='margin-top:10px;font-size:13.5px'><b>{_t('quality_in_bear_title', lang)}:</b> "
                f"{chips}</div>"
            )

    table = (
        "<table style='border-collapse:collapse;width:100%'>"
        f"<thead><tr><th style='text-align:left;padding:6px 10px;font-size:12px;color:#9db0c6'>Ticker</th>"
        f"<th style='text-align:left;padding:6px 10px;font-size:12px;color:#9db0c6'>Name</th>"
        f"<th style='text-align:left;padding:6px 10px;font-size:12px;color:#9db0c6'>12m</th>"
        f"<th style='text-align:left;padding:6px 10px;font-size:12px;color:#9db0c6'>MOS%</th>"
        f"<th style='text-align:left;padding:6px 10px;font-size:12px;color:#9db0c6'>Quality</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )
    return table + bear_quality_html


def render_full_view(industry_key, universe, lang="en"):
    import streamlit as st

    industry = ic.INDUSTRIES_BY_KEY.get(industry_key)
    if industry is None or universe not in ic.UNIVERSES:
        render_cards_view(lang=lang)
        return

    if st.button("\u2190 " + _t("back_to_all", lang), key="industries_back"):
        st.query_params.clear()
        st.rerun()

    result = industries_store.get_industry_result(industry_key, universe)
    label = result.get("label") if result else None
    st.markdown(
        f"<div style='display:flex;flex-wrap:wrap;align-items:center;gap:12px'>"
        f"<h1 style='margin:0;font-size:28px'>{industry['name']} &middot; {ic.UNIVERSE_LABELS.get(universe, universe)}</h1>"
        f"{_label_badge_html(label, lang, font_size='13px', padding='5px 13px')}</div>",
        unsafe_allow_html=True,
    )
    if not label:
        reason = (result or {}).get("reason") or "too_few_companies"
        st.info(_no_label_text(reason, lang))
    else:
        st.caption(_duration_text(result, lang) + " &middot; " + _t("change_since_began", lang) + " "
                    + _pct_str(result.get("pct_change_since_began")), unsafe_allow_html=True)
        fig = _phase_chart(industry_key, universe, lang, weeks_back=260, height=340)
        if fig is not None:
            import compounder_ui
            compounder_ui.sdd_plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

    # Same industry, every universe - mini cards.
    mini_cols = st.columns(len(ic.UNIVERSES))
    for col, u in zip(mini_cols, ic.UNIVERSES):
        with col:
            u_result = industries_store.get_industry_result(industry_key, u)
            u_label = u_result.get("label") if u_result else None
            u_badge = _label_badge_html(u_label, lang, font_size="11px", padding="3px 9px")
            if not u_badge:
                u_badge = "<span style='font-size:12px;color:#7a8ba3'>-</span>"
            st.markdown(
                f"<div style='background:#0f1a2e;border:1px solid #1f3352;border-radius:10px;padding:10px'>"
                f"<div style='font-size:12px;color:#9db0c6'>{ic.UNIVERSE_LABELS.get(u, u)}</div>"
                f"{u_badge}"
                f"</div>", unsafe_allow_html=True,
            )

    if universe == "usa":
        fund_check = industries_store.get_fund_check(industry_key)
        if fund_check:
            if fund_check.get("agrees") is True:
                st.caption(_t("fund_agrees", lang, fund=fund_check["fund"]))
            elif fund_check.get("agrees") is False:
                st.caption(_t("fund_disagrees", lang, fund=fund_check["fund"], label=fund_check.get("fund_label") or ""))

    explanation = None
    try:
        explanation = industries_store.get_explanation(industry_key)
    except Exception:
        explanation = None
    if explanation and (INDUSTRIES_AI_LIVE or _is_owner()):
        snapshot = explanation.get("label_snapshot") or {}
        if ie.label_direction(snapshot.get(universe)) != ie.label_direction(label):
            st.info(_t("label_changed_since_explanation", lang,
                       date=str(explanation.get("last_good_at") or "")[:10]))
        else:
            st.markdown(
                f"<div style='background:#121f36;border:1px solid #1f3352;border-radius:14px;"
                f"padding:18px 20px'><h2 style='margin:0 0 10px;font-size:18px'>"
                f"{_t('view_in_short_title', lang)}</h2>"
                f"<p style='margin:0;font-size:15.5px;line-height:1.6;color:#d5dfeb;max-width:900px'>"
                f"{explanation['summary']}</p>"
                f"<p style='margin:10px 0 0;font-size:13.5px;color:#a3b5ca'>{explanation.get('what_changed') or ''}</p>"
                f"</div>", unsafe_allow_html=True,
            )
            note = (explanation.get("universe_notes") or {}).get(universe)
            if note:
                st.caption(note)

    col1, col2 = st.columns(2)
    with col1:
        st.markdown(_driver_box_html(industry_key, "tailwind", universe, lang), unsafe_allow_html=True)
    with col2:
        st.markdown(_driver_box_html(industry_key, "headwind", universe, lang), unsafe_allow_html=True)

    if explanation and (INDUSTRIES_AI_LIVE or _is_owner()):
        col3, col4 = st.columns(2)
        with col3:
            col_type = explanation.get("cycle_or_lasting")
            st.markdown(
                f"<div style='background:#121f36;border:1px solid #1f3352;border-radius:14px;padding:18px 20px'>"
                f"<h2 style='margin:0 0 10px;font-size:18px'>{_t('cycle_or_lasting_title', lang)}</h2>"
                f"<b>{_t('cycle.' + (col_type or 'cycle'), lang)}</b>"
                f"<p style='margin:8px 0 0;font-size:14.5px;line-height:1.5;color:#d5dfeb'>"
                f"{explanation.get('cycle_or_lasting_sentence') or ''}</p></div>", unsafe_allow_html=True,
            )
        with col4:
            items = "".join(f"<li>{w}</li>" for w in (explanation.get("what_could_end") or []))
            st.markdown(
                f"<div style='background:#121f36;border:1px solid #1f3352;border-radius:14px;padding:18px 20px'>"
                f"<h2 style='margin:0 0 10px;font-size:18px'>{_t('what_could_end_title', lang)}</h2>"
                f"<ul style='margin:0;padding-left:20px;font-size:14.5px;line-height:1.7;color:#d5dfeb'>"
                f"{items}</ul></div>", unsafe_allow_html=True,
            )

    st.markdown(
        f"<div style='background:#121f36;border:1px solid #1f3352;border-radius:14px;padding:18px 20px'>"
        f"<h2 style='margin:0 0 10px;font-size:18px'>{_t('companies_title', lang)}</h2>"
        + _companies_table_html(industry_key, universe, lang) + "</div>",
        unsafe_allow_html=True,
    )

    st.caption(_t("disclaimer", lang))
