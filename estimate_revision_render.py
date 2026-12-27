"""
estimate_revision_render.py

TASK 121A2 (Director-directed, urgent, 27 Dec 2026) - PART A3's
display half: the "Forecasts: EPS next year +4.2% over 90 days (up)"
line shown on every Top 200 card and on Deep Dive, and the data this
feature's own Up/Flat/Down filter reads. Same "*_render.py owns
markup, a *_PUBLIC switch gates visibility, owner always sees it"
split every other Top 200 card extra (TASK 108B's Temporary setback
box, TASK 116's Cyclical gems line) already uses - see temp_setback_
render.py's own module docstring for the precedent this mirrors.

Never calls yfinance - this module is pure display over what
signal_record_job.py's own nightly run already saved
(signal_record_store.py). A ticker with no saved estimate-revision
data yet (the job hasn't run, or Yahoo had no analyst coverage for
it) simply shows no line at all - never a placeholder, never a
guessed value.

Switch (same {"1","true","yes","on"} truthy convention as every other
*_PUBLIC switch on this site):
  ESTIMATE_REVISIONS_PUBLIC - unset/false: the forecast line (card AND
                              Deep Dive) and the Up/Flat/Down filter
                              are owner-only. Owner always sees both,
                              regardless of this switch.
"""
import html
import os

import i18n
import signal_record_store


def _truthy(v):
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


ESTIMATE_REVISIONS_PUBLIC = _truthy(os.environ.get("ESTIMATE_REVISIONS_PUBLIC"))


def _is_owner():
    """Deferred, FAIL-CLOSED owner check - same shape as temp_setback_
    render.py's own _is_owner() (this module has no top-level
    dependency on ai_gate/paywall_engine either)."""
    try:
        import ai_gate
        import paywall_engine
        return bool(ai_gate.is_owner(paywall_engine.current_user_email()))
    except Exception:
        return False


def visible_to_current_viewer():
    """Public helper (TASK 121A2's own AppTest capture tool, and
    app.py's Deep Dive caller, both need this exact same check without
    duplicating the two-part OR)."""
    return ESTIMATE_REVISIONS_PUBLIC or _is_owner()


_DIRECTION_ARROW = {"up": "\u2191", "down": "\u2193", "flat": "\u2192"}


def _latest_revision_for_ticker(ticker):
    """One ticker's own latest saved revision fields, or None - a
    single-row lookup (signal_record_store.get_signal_history(ticker,
    limit=1)), same "card box does its own single-ticker lookup, no
    batch plumbing" convention temp_setback_render.card_box_html()
    already uses for every OTHER Top 200 card extra."""
    rows = signal_record_store.get_signal_history(ticker, limit=1)
    if not rows:
        return None
    row = rows[0]
    direction = row.get("estimate_revision_direction")
    pct = row.get("estimate_revision_90d_pct")
    if direction is None or pct is None:
        return None
    return {"direction": direction, "pct": pct}


def forecast_line_html(ticker, lang):
    """The card/Deep Dive line - "Forecasts: EPS next year +4.2% over
    90 days (\u2191 up)" (or "...-1.8%... (\u2193 down)" / "...+0.3%...
    (\u2192 flat)"). Returns "" (nothing is drawn) when this isn't
    visible to the current viewer, or when `ticker` has no saved
    revision data yet - the exact same "return '' " convention as
    temp_setback_render.card_box_html()'s own public/owner gate, so
    the public page is byte-identical by construction whenever this
    feature is off."""
    if not visible_to_current_viewer():
        return ""
    revision = _latest_revision_for_ticker(ticker)
    if revision is None:
        return ""
    pct = revision["pct"]
    direction = revision["direction"]
    arrow = _DIRECTION_ARROW.get(direction, "")
    direction_label = html.escape(i18n.t(f"estimate_revision.direction.{direction}", lang))
    sign = "+" if pct >= 0 else ""
    label = html.escape(i18n.t("estimate_revision.forecast_line", lang))
    return (
        "<div style='margin-top:6px;font-size:12.5px;color:#8aa0b8;'>"
        f"<b style='color:#a8b8cc;'>{label}:</b> "
        f"{sign}{pct:.1f}% {html.escape(arrow)} {direction_label}"
        "</div>"
    )


def direction_lookup_for_filter(tickers):
    """{ticker: direction} for the Up/Flat/Down filter - built from
    signal_record_store.get_latest_estimate_revisions(), the ONE
    genuinely batch read this feature needs (filtering, unlike
    rendering one card's own line, naturally touches every row in the
    list at once). Owner-only/ESTIMATE_REVISIONS_PUBLIC-gated the same
    way as forecast_line_html() - an empty dict when not visible, so
    the filter itself has nothing to match against and is a no-op."""
    if not visible_to_current_viewer():
        return {}
    revisions = signal_record_store.get_latest_estimate_revisions(tickers)
    return {ticker: data["direction"] for ticker, data in revisions.items()}
