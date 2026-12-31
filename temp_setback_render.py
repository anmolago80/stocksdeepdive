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

# TASK 115B (Director-directed, 25 Dec 2026, Part B item 6) - "Temporary
# setback V2" display switches, same unset/false=owner-only convention
# as TEMP_SETBACK_PUBLIC above:
#   TEMP_SETBACK_V2_LIVE   - read by temp_setback_v2_ai_engine.ai_live(),
#                            not here - gates the real scheduled AI
#                            call. This module only ever SHOWS a V2
#                            analysis that already exists on file, so it
#                            re-reads the same env var independently
#                            (same split as TEMP_SETBACK_AI_LIVE/this
#                            module's own TEMP_SETBACK_PUBLIC above) -
#                            "off" here means even an existing V2 row
#                            is never shown, matching "until the owner
#                            switches it on, the nightly job keeps the
#                            current display" (V2's OWN display, not
#                            merely its own AI calls, stays off too).
#   TEMP_SETBACK_V2_PUBLIC - unset/false: the V2 card/full analysis is
#                            owner-only, same "owner always sees it"
#                            rule as every other *_PUBLIC switch here.
TEMP_SETBACK_V2_LIVE = _truthy(os.environ.get("TEMP_SETBACK_V2_LIVE"))
TEMP_SETBACK_V2_PUBLIC = _truthy(os.environ.get("TEMP_SETBACK_V2_PUBLIC"))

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


def _v2_visible_to_current_viewer():
    """TASK 115B (Part B item 6): the V2 card is shown only when the
    switch itself is live AND (TEMP_SETBACK_V2_PUBLIC is on OR the
    current viewer is the owner) - "owner always sees it" rule, same
    shape as TEMP_SETBACK_PUBLIC's own check in card_box_html()
    below."""
    return TEMP_SETBACK_V2_LIVE and (TEMP_SETBACK_V2_PUBLIC or _is_owner())


_V2_COLOUR_BADGE_STYLE = {
    "green": ("#0f3d24", "#1f6f43", "#4ade80"),
    "light_green": ("#133a26", "#2f8f5b", "#86efac"),
    "amber": ("#3a2f0f", "#8a6d1a", "#fbbf24"),
    "red": ("#3a1414", "#8a2a2a", "#f87171"),
}


def _v2_colour_badge_html(colour, colour_label):
    bg, border, fg = _V2_COLOUR_BADGE_STYLE.get(colour, ("#1a2333", "#2a3f63", "#7f95b3"))
    return (
        f"<span style='background:{bg};border:1px solid {border};color:{fg};"
        "border-radius:6px;padding:1px 8px;font-weight:700;font-size:11px;"
        f"display:inline-block;'>{html.escape(colour_label or '')}</span>"
    )


def _v2_in_top200(ticker):
    try:
        import top100_store
        return any(r.get("ticker") == ticker for r in
                   top100_store.current_pool() + top100_store.current_asx_extension())
    except Exception:
        return False


def _market_vs_evidence_text(market_expectation, evidence_against):
    """TASK 135 Step 2B - combines the two "market belief vs evidence"
    sentences under the one label the Director's spec asks for. "" for
    a V2 row saved before this task (both absent) - same empty-string-
    for-missing-value convention v2_full_analysis_html()'s own rows
    list already uses for every other field."""
    market_expectation = market_expectation or ""
    evidence_against = evidence_against or ""
    if not market_expectation:
        return ""
    if evidence_against:
        return f"{market_expectation} \u2014 {evidence_against}"
    return market_expectation


def v2_card_html(ticker, lang, company_name=None):
    """TASK 115B (Part B item 6) - the V2 card: colour badge + label,
    line 1 (fall · trigger · damage), line 2 (company vs industry/
    peers/market numbers), line 3 (verdict + confidence + the
    colour's own watch/opportunity text), a "Badge: Also in Top 200"
    marker when applicable. Returns "" when there is no V2 analysis
    for this ticker, or V2 isn't visible to the current viewer -
    callers fall back to the V1 box in that case (see card_box_html()
    below)."""
    explanation = temp_setback_store.get_v2_explanation(ticker)
    if not explanation:
        return ""
    colour, colour_label = explanation.get("colour"), explanation.get("colour_label")
    fall_pct = explanation.get("fall_pct")
    fall_text = f"-{abs(fall_pct):.0f}% " if fall_pct is not None else ""
    trigger = explanation.get("trigger_sentence") or ""
    damage = explanation.get("damage_to_long_term_earnings") or ""
    verdict = explanation.get("verdict") or ""
    confidence = explanation.get("confidence") or ""
    verdict_label = _t(f"temp_setback.v2.verdict.{verdict}", lang) if verdict else ""
    confidence_label = _t(f"temp_setback.v2.confidence.{confidence}", lang) if confidence else ""

    line1 = " \u00b7 ".join(p for p in (fall_text.strip(), trigger, damage) if p)
    line3 = f"{_t('temp_setback.v2.verdict_label', lang)}: {verdict_label} ({confidence_label})"
    if colour in ("amber",):
        line3 += f" \u00b7 {_t('temp_setback.v2.watch_label', lang)}"

    # TASK 135 Step 2B (Director-directed, owner-approved, 31 Dec
    # 2026) - "market belief vs evidence": absent (empty string via
    # .get()) for a V2 row saved before this task - line4 simply
    # doesn't render for those, exactly as the Director's own "old
    # answers display fine" requirement expects.
    market_expectation = explanation.get("market_expectation_sentence") or ""
    evidence_against = explanation.get("evidence_against_sentence") or ""
    line4 = ""
    if market_expectation:
        line4 = f"{_t('temp_setback.v2.market_vs_evidence_label', lang)}: {market_expectation}"
        if evidence_against:
            line4 += f" \u2014 {evidence_against}"
    line4_html = (f"<div style='margin-top:2px;color:#8aa0b8;'>{html.escape(line4)}</div>"
                  if line4 else "")

    badge = (
        f"<span style='margin-left:6px;color:#fbbf24;font-size:10.5px;'>"
        f"\u2b50 {html.escape(_t('temp_setback.v2.also_in_top200', lang))}</span>"
        if _v2_in_top200(ticker) else ""
    )

    return (
        "<div style='margin-top:6px;font-size:12.5px;color:#c6d3e6;border:1px solid #2a3f63;"
        "border-radius:8px;padding:8px 10px;background:#0f1a2e;'>"
        f"<div>{_v2_colour_badge_html(colour, colour_label)}{badge}</div>"
        f"<div style='margin-top:4px;'>{html.escape(line1)}</div>"
        f"<div style='margin-top:2px;color:#8aa0b8;'>{html.escape(line3)}</div>"
        f"{line4_html}"
        "</div>"
    )


def v2_full_analysis_html(ticker, lang):
    """Part B item 6's own "Open full analysis" expansion - the five
    answers, precedent, permanent-if, recovery signals and dated
    sources (with links, resolved against temp_setback_v2_headlines).
    "" if there is no V2 analysis on file."""
    explanation = temp_setback_store.get_v2_explanation(ticker)
    if not explanation:
        return ""
    headlines_by_id = {h["id"]: h for h in (temp_setback_store.get_v2_headlines(ticker) or [])}
    sources_html = "".join(
        f"<li><a href='{html.escape(h.get('link') or '#')}' target='_blank' rel='noopener'>"
        f"{html.escape(h.get('title') or h['id'])}</a> ({html.escape(h.get('date') or '')})</li>"
        for sid in (explanation.get("source_ids") or [])
        if (h := headlines_by_id.get(sid))
    )
    recovery_html = "".join(
        f"<li>{html.escape(s.get('signal', ''))} \u2014 {html.escape(s.get('expected_timing', ''))}</li>"
        for s in (explanation.get("recovery_signals") or []) if isinstance(s, dict)
    )
    rows = [
        (_t("temp_setback.v2.trigger_label", lang), explanation.get("trigger_sentence")),
        (_t("temp_setback.v2.scope_label", lang), explanation.get("scope")),
        (_t("temp_setback.v2.can_absorb_label", lang), explanation.get("can_absorb_sentence")),
        (_t("temp_setback.v2.earning_power_label", lang), explanation.get("earning_power_sentence")),
        (_t("temp_setback.v2.precedent_label", lang), explanation.get("precedent_sentence")),
        # TASK 135 Step 2B: absent (None via .get()) for a V2 row saved
        # before this task - renders as an empty string, same as every
        # other field in this list already does for a missing value.
        (_t("temp_setback.v2.market_vs_evidence_label", lang),
         _market_vs_evidence_text(explanation.get("market_expectation_sentence"),
                                   explanation.get("evidence_against_sentence"))),
        (_t("temp_setback.v2.permanent_if_label", lang), explanation.get("permanent_if")),
    ]
    body = "".join(
        f"<div style='margin-top:4px;'><b>{html.escape(label)}:</b> {html.escape(value or '')}</div>"
        for label, value in rows
    )
    return (
        "<div style='margin-top:6px;font-size:12.5px;color:#c6d3e6;'>"
        f"{body}"
        f"<div style='margin-top:4px;'><b>{html.escape(_t('temp_setback.v2.recovery_signals_label', lang))}:"
        f"</b><ul>{recovery_html}</ul></div>"
        f"<div style='margin-top:4px;'><b>{html.escape(_t('temp_setback.v2.sources_label', lang))}:"
        f"</b><ul>{sources_html}</ul></div>"
        f"<div style='margin-top:6px;color:#8aa0b8;'>{html.escape(_t('temp_setback.v2.disclaimer', lang))}</div>"
        "</div>"
    )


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
    caller.

    TASK 116 (Director-directed, 26 Dec 2026, item 7): a cyclical
    company (cyclical_gems_render.is_cyclical() - the store-cached Step
    0 membership check) gets a COMPLETELY DIFFERENT card line
    ("Cyclical company - see Cyclical gems (<colour>)" / "Cyclical
    company - <reason>") instead of EITHER this function's own V1 text
    or TASK 115B's own V2 card below - this single `if` is the ONE
    dispatch point every one of top100_render.py's 5 card_box_html()
    call sites automatically picks up, per this task's own "do NOT
    duplicate the dispatch logic 5 times - put it in one place"
    instruction. Checked FIRST, ahead of the V2 check right below: a
    cyclical company is excluded from Temporary setback's own assessed
    universe entirely (temp_setback_engine.assessed_universe() AND,
    once TASK 115B's own assessed_universe_v2() exists, that too - see
    this task's own handback report), so it should never actually have
    a V1 OR a V2 result on file to fall back to in the first place;
    checking cyclical first rather than after the V2 check makes that
    true by construction here too, not merely by the exclusion upstream
    - belt and braces, never both displays for the same ticker. Non-
    cyclical companies are completely unaffected - this branch is
    simply never taken for them, and TASK 115B's own V2-vs-V1 choice
    right below is untouched.

    TASK 115B (Part B item 6): "the Top 200 commentary is never
    repeated" - when a V2 analysis exists for this ticker AND V2 is
    visible to the current viewer, the V2 card REPLACES this V1 box
    entirely (never both). V1's own box (below) is otherwise byte-for-
    byte unchanged - a ticker with no V2 analysis, or when V2 isn't
    visible (switch off, or owner-only and viewer isn't the owner),
    always falls back to it, exactly as before this task."""
    try:
        import cyclical_gems_render
        if cyclical_gems_render.is_cyclical(ticker):
            return cyclical_gems_render.card_line_html(ticker, lang)
    except Exception:
        pass  # fail safe to the ORDINARY Temporary setback/V2 line below

    if _v2_visible_to_current_viewer():
        v2_html = v2_card_html(ticker, lang)
        if v2_html:
            return v2_html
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


def _entry_for_ticker(ticker, universe_entry, lang, mq=None):
    """`mq` is this ticker's own {"mos_pct", "quality"} dict, normally
    already computed by the caller via ONE _mos_quality_by_ticker(all
    tickers) call (see passed_entries() below) - HOTFIX 2 (Director-
    directed, owner-approved, 31 Dec 2026, confirmed live in Railway
    logs: ~75 "quality exception: admitted" lines, i.e. ~75 full
    top100_engine._build_best_by_ticker() rebuilds, for ONE Temporary
    setback tab page load taking ~2 minutes). Falls back to computing
    it for just this one ticker when the caller doesn't already have a
    batch result (kept for any future caller that only ever needs a
    single ticker - never used by passed_entries() itself)."""
    check_result = temp_setback_store.get_check_result(ticker) or {}
    checks = check_result.get("checks") or {}
    price_fall = (checks.get("price_fall") or {}).get("fall_from_3y_high_pct")
    explanation = temp_setback_store.get_explanation(ticker) or {}
    if mq is None:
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
    fall" rule) - the tab's own full, unfiltered list.

    HOTFIX 2 (Director-directed, owner-approved, 31 Dec 2026): _mos_
    quality_by_ticker() is computed ONCE here for every passed ticker
    together (it was already internally batch-shaped - one top100_
    store.current_pool()/current_asx_extension() read plus one
    top100_engine.quality_moat_by_ticker() call regardless of how many
    tickers are passed in) - _entry_for_ticker() used to call it itself
    with a single-ticker list, once PER TICKER, so a page with ~75
    passed tickers paid for ~75 full quality_moat_by_ticker() ->
    _build_best_by_ticker() cross-universe rebuilds instead of one."""
    universe = temp_setback_store.get_universe()
    tickers = passed_both_steps()
    mq_by_ticker = _mos_quality_by_ticker(tickers)
    entries = [_entry_for_ticker(t, universe.get(t) or {}, lang, mq=mq_by_ticker.get(t))
               for t in tickers]
    entries.sort(key=lambda e: (e["price_fall_pct"] is None, -(e["price_fall_pct"] or 0)))
    return entries


def _combined_tab_entries(lang):
    """HOTFIX 2 PART B (Director-directed, owner-approved, 31 Dec
    2026, owner decision): when V2 is visible, the Temporary setback
    tab shows ONE list instead of two - every company that passed V1
    both steps OR has a V2 explanation (temp_setback_store.passed_
    step2_v2_tickers()), each company exactly once (a company with
    BOTH is a single entry, never duplicated). Sort: V2 colour group
    first - green -> light_green -> amber -> red (temp_setback_v2_
    engine.COLOUR_SORT_ORDER) - then every company with no V2 result
    yet; biggest price fall first WITHIN each group. Every entry has
    the SAME shape passed_entries() already returns, plus "v2_colour"
    (None when this ticker has no V2 result) - _render_standard_
    cards() reads that to draw the "full analysis" expander (PART B4)
    only under a card that actually has one.

    Only ONE _mos_quality_by_ticker() call for the WHOLE combined set
    (V1 and V2-only tickers together) - same "once per page render,
    never once per ticker" fix as passed_entries() above, so turning
    V2 on never reintroduces the per-ticker rebuild cost this hotfix
    exists to remove."""
    import temp_setback_v2_engine as v2e

    v1_tickers = passed_both_steps()
    explanations = {t: temp_setback_store.get_v2_explanation(t)
                    for t in temp_setback_store.passed_step2_v2_tickers()}
    explanations = {t: e for t, e in explanations.items() if e}

    all_tickers = sorted(set(v1_tickers) | set(explanations))
    mq_by_ticker = _mos_quality_by_ticker(all_tickers)
    universe = temp_setback_store.get_universe()

    entries_by_ticker = {t: _entry_for_ticker(t, universe.get(t) or {}, lang, mq=mq_by_ticker.get(t))
                         for t in v1_tickers}
    for t, explanation in explanations.items():
        if t not in entries_by_ticker:
            # V2-only ticker - never passed V1's own 2 steps, so it has
            # no check_result/V1 explanation to read price_fall_pct/
            # cause_type from - its own V2 explanation's own fall_pct
            # is the only "price fall" figure that exists for it, and
            # cause_type stays None (PART B5: "cause type still reads
            # the V1 cause where one exists" - there is none here).
            universe_entry = universe.get(t) or {}
            mq = mq_by_ticker.get(t) or {}
            entries_by_ticker[t] = {
                "ticker": t,
                "company_name": universe_entry.get("company_name") or t,
                "source_tabs": universe_entry.get("source_tabs") or [],
                "source_tabs_display": _source_tab_display(universe_entry.get("source_tabs") or [], lang),
                "price_fall_pct": explanation.get("fall_pct"),
                "checks": {},
                "cause_type": None, "cause_label": "", "cause_sentence": None,
                "why_temporary": None, "what_would_make_permanent": None,
                "mos_pct": mq.get("mos_pct"), "quality": mq.get("quality"),
            }
        entries_by_ticker[t]["v2_colour"] = explanation.get("colour")

    for e in entries_by_ticker.values():
        e.setdefault("v2_colour", None)

    entries = list(entries_by_ticker.values())
    entries.sort(key=lambda e: (
        v2e.COLOUR_SORT_ORDER.get(e["v2_colour"], 9) if e["v2_colour"] else 9,
        e["price_fall_pct"] is None, -(e["price_fall_pct"] or 0),
    ))
    return entries


def _render_standard_cards(filtered, lang):
    """TASK 135 Step 2A (Director-directed, owner-approved, 31 Dec
    2026) - replaces this tab's own short _entry_card_html() (removed)
    with the SAME card every other Top 200 tab uses, so a company in
    this tab looks identical to its card on top_200/quality_on_sale/
    near_cutoff (every one of which already renders via top100_render.
    _render_row() for a RATED company - see that function's own
    docstring/near_cutoff's own comment: "the SAME _render_row() every
    other tab uses") - with the setback box (card_box_html) inside,
    same as every other tab's card, since _render_row() already embeds
    it (as does the NOT RATED fallback below). The "Checks passed"
    line _entry_card_html() used to show is gone - this card has no
    such line.

    top100_render.py imports THIS module at its own top level (for
    card_box_html), so the reverse import here is deliberately lazy
    (same pattern this file's own _is_owner() already uses for ai_gate/
    paywall_engine) - safe, since by the time this function actually
    runs, both modules have already finished their own top-level
    load.

    Dispatch per entry: a RATED company (current Top 200 pool/ASX
    extension member, or - same enrichment fallback quality_on_sale/
    near_cutoff's own non-pool candidates use - any other ticker, fed
    through top100_engine._build_best_by_ticker() + _enrich_rows())
    gets the full _render_row() card. Everything else (never scored,
    NOT RATED, or a lookup failure) gets the SAME compact card the
    site's own public "Not rated" section uses (_not_rated_row_html()/
    _not_rated_row_detail()) - also with the setback box embedded.
    This never changes any Top 200 rule/score/ranking/selection: it
    only decides which of the site's own EXISTING card-rendering
    functions draws each already-selected setback-tab company.

    JUDGMENT CALL (flagged for Director review, since the setback
    universe also admits Rising-Stars-only candidates - temp_setback_
    engine.assessed_universe()'s own "rising_stars" source - who have
    no pool/extension membership at all): such a candidate, if unrated,
    renders via this SAME generic NOT RATED card rather than the
    Rising Stars tab's own bespoke waiting-row card. This keeps every
    unrated company in this tab visually consistent with ONE standard
    "not yet rated" treatment (the one already used site-wide for any
    ticker outside the current pool/extension) rather than a third,
    source-dependent variant - "identical to the other tabs" is read
    here as "the standard pool-or-not-rated card", the shape 3 of the
    4 source tabs already use."""
    import streamlit as st
    import top100_render

    scores = top100_render.top100_store.latest_scores_for_model(
        top100_render.top100_engine.MODEL_TOP100, top100_render.top100_engine.RUBRIC_VERSION)
    failures = top100_render.top100_store.score_failures_for_model(
        top100_render.top100_engine.MODEL_TOP100, top100_render.top100_engine.RUBRIC_VERSION)

    by_ticker = {r["ticker"]: r for r in
                 top100_render._enriched_pool() + top100_render._enriched_asx_extension()}
    missing = [e["ticker"] for e in filtered if e["ticker"] not in by_ticker]
    if missing:
        try:
            best_by_ticker, _ = top100_render.top100_engine._build_best_by_ticker()
            extra_rows = [best_by_ticker[t] for t in missing if t in best_by_ticker]
            if extra_rows:
                for r in top100_render._enrich_rows(extra_rows, scores, failures):
                    by_ticker[r["ticker"]] = r
        except Exception as e:
            print(f"[temp_setback] render: failed to enrich non-pool/extension "
                  f"entries ({missing}): {e}")

    finer_industry = top100_render._finer_industry_by_ticker()
    for rank, entry in enumerate(filtered, start=1):
        ticker = entry["ticker"]
        row = by_ticker.get(ticker)
        if row and row.get("score_row") and row.get("composite") is not None \
                and not (row["score_row"] or {}).get("not_rated"):
            top100_render._render_row(rank, row, lang, finer_industry.get(ticker), top100_render.SORT_RESEARCH)
        else:
            detail = top100_render._not_rated_row_detail(
                row or {"ticker": ticker, "company_name": entry["company_name"]}, scores, failures)
            st.markdown(top100_render._not_rated_row_html(detail, lang), unsafe_allow_html=True)
        # HOTFIX 2 PART B4 (Director-directed, owner-approved, 31 Dec
        # 2026): a collapsed "<TICKER> - full analysis" expander under
        # each card that HAS a V2 result (entry["v2_colour"] is only
        # ever set by _combined_tab_entries() - a V1-only entry from
        # passed_entries() simply has no such key, so .get() here is
        # None and no expander is drawn - V2-off/not-visible behaviour
        # is therefore untouched, matching PART B6).
        if entry.get("v2_colour") is not None:
            with st.expander(f"{ticker} \u2013 {_t('temp_setback.v2.open_full_analysis', lang)}"):
                st.markdown(v2_full_analysis_html(ticker, lang), unsafe_allow_html=True)


def v2_passed_entries():
    """[(ticker, explanation), ...] - every ticker with a V2 analysis
    on file, sorted green -> light green -> amber -> red, biggest fall
    first within each colour (Part B item 5's own tab-sort rule)."""
    import temp_setback_v2_engine as v2e
    rows = [(t, temp_setback_store.get_v2_explanation(t)) for t in temp_setback_store.passed_step2_v2_tickers()]
    rows = [(t, e) for t, e in rows if e]
    rows.sort(key=lambda te: (v2e.COLOUR_SORT_ORDER.get(te[1].get("colour"), 9),
                               -abs(te[1].get("fall_pct") or 0)))
    return rows


def render_v2_section(lang="en"):
    """TASK 115B (Part B item 6) - originally an ADDITIVE section drawn
    above the V1 tab body, ONLY when _v2_visible_to_current_viewer().

    HOTFIX 2 PART B (Director-directed, owner-approved, 31 Dec 2026,
    owner decision): no longer called from render_tab() - it
    duplicated every V2-analysed company (once here, once again in
    the standard-card list, which already shows the same V2 box via
    card_box_html()). render_tab() now shows ONE combined list
    (_combined_tab_entries()) instead. Kept, unused in production,
    because tests/test_director_task115b_temp_setback_v2.py still
    tests v2_passed_entries()'s own sort order directly."""
    import streamlit as st
    rows = v2_passed_entries()
    if not rows:
        return
    st.caption(_t("temp_setback.v2.disclaimer", lang))
    for ticker, explanation in rows:
        st.markdown(v2_card_html(ticker, lang), unsafe_allow_html=True)
        with st.expander(f"{ticker} \u2013 {_t('temp_setback.v2.open_full_analysis', lang)}"):
            st.markdown(v2_full_analysis_html(ticker, lang), unsafe_allow_html=True)


def render_tab(lang="en"):
    """The "Temporary setback" tab body: filters (source tab, universe,
    cause type), the passed-both-steps list sorted by price fall, and
    the Director's own exact empty-state text when there is none.

    HOTFIX 2 PART B (Director-directed, owner-approved, 31 Dec 2026,
    owner decision): TASK 115B's own render_v2_section() (a SEPARATE
    compact V2 list drawn above the standard cards) is no longer
    called here - it duplicated every V2-analysed company (once in
    that list, once again in the standard-card list below, since the
    standard card already shows the SAME V2 box via card_box_html()).
    When V2 is visible to the current viewer, this tab now shows ONE
    list (_combined_tab_entries() - every company that passed V1 both
    steps OR has a V2 explanation, each exactly once, V2 colour-
    sorted) instead of the plain V1-only passed_entries() list; when
    V2 is off (or owner-only and this viewer isn't the owner), this
    function's own behaviour is byte-for-byte identical to before
    this task (plain passed_entries(), sorted by price fall alone).
    render_v2_section()/v2_passed_entries() themselves are kept (not
    deleted - still directly tested by tests/test_director_
    task115b_temp_setback_v2.py), just no longer called from here."""
    import streamlit as st
    import peer_context

    st.caption(_t("temp_setback.subtitle", lang))
    entries = _combined_tab_entries(lang) if _v2_visible_to_current_viewer() else passed_entries(lang)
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
        _render_standard_cards(filtered, lang)
    st.caption(_t("temp_setback.disclaimer", lang))
