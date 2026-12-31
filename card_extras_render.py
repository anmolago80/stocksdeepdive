"""
card_extras_render.py

TASK 138 PARTS B/C/D (Director-directed, owner-approved, 31 Dec 2026)
- display layer for card_extras_engine.py/card_extras_store.py's own
stored per-ticker results (TASK 123 Stage 1, extended by TASK 123B).
DISPLAY ONLY: this module never computes anything, never calls
check_company() or any of its sub-checks itself, and never feeds any
of this into Top 200's score/rank - it only formats whatever the
nightly card_extras job (scheduler_engine.py, calling card_extras_
engine.run_nightly_check()) last stored.

Two surfaces:
  - card_extras_chip_row_html(ticker, lang) - ONE compact chip row,
    called from top100_render._render_row() right under the score
    chips, on every Top 200 card (every tab that uses the standard
    card, including Temporary setback, which also renders through
    that same function - see HOTFIX 2's own investigation this
    session confirming that call path).
  - deep_dive_growth_economics_html(ticker, lang) - the fuller
    "Growth economics" section for the Deep Dive page (app.py's
    page_deep_dive()), showing the full stored sentences plus a
    scales note (Deep Dive only, never on cards).

PART B's own CARD_EXTRAS_LIVE switch (off/unset: owner-only; "1":
everyone) is card_extras_engine.card_extras_live() - read fresh on
every call there, never duplicated here.

Colours reuse top100_render.py's own existing chip palette (deferred
import - top100_render.py imports this module at its own top level
to call card_extras_chip_row_html(), so this module must import
top100_render() lazily, inside each function, same "avoid the
circular import" shape temp_setback_render.py's own _is_owner()-
adjacent call sites already use for the same top100_render
dependency) - never new hex values, per the Director's own "using the
card's existing palette" instruction:
  _SHELF_CHIP_QUALITY_EXCEPTION (green)  - good: Capital to grow Very
      low/Low, Payback Very fast/Fast, Insider Buying.
  _SHELF_CHIP_NOT_RATED (amber)          - caution: Capital to grow
      Medium, Payback Moderate.
  _SHELF_CHIP_DROP (red)                 - bad: Capital to grow High,
      Payback Slow/Poor, Insider Selling.
  _SHELF_CHIP_AWAITING (grey/neutral)    - everything else: Fixed
      costs (always - High/Medium/Low is information, not good/bad,
      per the Director's own spec), not-measurable chips, Payback Too
      early/Not paying back, Insider Mixed/None, the 10% holder chip.
"""
import card_extras_engine as cee
import card_extras_store


def _fmt_money_short(value, always_sign=False):
    """"$648k"/"$7.0m"/"$414m"/"$1.2bn" - the Director's own TASK 138
    PART C money-short-format spec: <1m -> "k" (no decimal), >=1m -> "m"
    (one decimal under 100m, none at/above 100m), >=1bn -> "bn" (one
    decimal). `always_sign` (insider values always show a sign per the
    spec; capital-to-grow/fixed-costs cents figures don't use this
    helper at all, so the default is cosmetic-only elsewhere)."""
    value = value or 0.0
    sign = ("+" if value >= 0 else "-") if always_sign else ("-" if value < 0 else "")
    av = abs(value)
    if av < 1_000:
        body = f"{av:.0f}"
    elif av < 1_000_000:
        body = f"{av / 1_000:.0f}k"
    elif av < 1_000_000_000:
        body = f"{av / 1_000_000:.1f}m" if av < 100_000_000 else f"{av / 1_000_000:.0f}m"
    else:
        body = f"{av / 1_000_000_000:.1f}bn"
    return f"{sign}${body}"


def _short_not_measurable_reason(reason):
    """card_extras_engine's own "Not measurable - <short reason>"
    convention (check_capital_to_grow()/its payback cascade) ->
    "<short reason>" alone, for the chip's "(...)" parenthetical.
    check_fixed_costs()'s own not-measurable `reason` has no such
    prefix to begin with (cyclical_gems_engine.check_operating_
    leverage()'s own "detail" strings are already short phrases) -
    this is a no-op for that case."""
    prefix = "Not measurable - "
    if reason.startswith(prefix):
        return reason[len(prefix):]
    return reason


def _is_owner():
    """Deferred, fail-closed owner check - same shape as temp_setback_
    render.py's own independent _is_owner() (this module has no top-
    level dependency on ai_gate/paywall_engine either)."""
    try:
        import ai_gate
        import paywall_engine
        return bool(ai_gate.is_owner(paywall_engine.current_user_email()))
    except Exception:
        return False


def _card_extras_visible_to_current_viewer():
    """TASK 138 PART B - CARD_EXTRAS_LIVE off/unset: owner only.
    "1": everyone."""
    return cee.card_extras_live() or _is_owner()


def _fixed_costs_chip(result):
    label = result.get("fixed_costs_label")
    if not label:
        return None
    import top100_render
    reason = result.get("fixed_costs_reason") or ""
    if label == cee.FIXED_COSTS_NOT_MEASURABLE:
        return (f"Fixed costs: not measurable ({_short_not_measurable_reason(reason)})",
                top100_render._SHELF_CHIP_AWAITING)
    if label == cee.FIXED_COSTS_PROFIT_FELL:
        return ("Fixed costs: profit fell as sales rose", top100_render._SHELF_CHIP_AWAITING)
    cents = result.get("fixed_costs_cents")
    text = f"Fixed costs: {label} ({round(cents)}c per $1)" if cents is not None else f"Fixed costs: {label}"
    return (text, top100_render._SHELF_CHIP_AWAITING)


_CAPITAL_BAND_COLOUR_KEYS = {
    cee.CAPITAL_VERY_LOW: "good", cee.CAPITAL_LOW: "good",
    cee.CAPITAL_MEDIUM: "caution", cee.CAPITAL_HIGH: "bad",
}
_PAYBACK_BAND_COLOUR_KEYS = {
    cee.PAYBACK_VERY_FAST: "good", cee.PAYBACK_FAST: "good",
    cee.PAYBACK_MODERATE: "caution", cee.PAYBACK_SLOW: "bad", cee.PAYBACK_POOR: "bad",
}


def _band_colour(top100_render_module, key):
    return {
        "good": top100_render_module._SHELF_CHIP_QUALITY_EXCEPTION,
        "caution": top100_render_module._SHELF_CHIP_NOT_RATED,
        "bad": top100_render_module._SHELF_CHIP_DROP,
        None: top100_render_module._SHELF_CHIP_AWAITING,
    }[key]


def _capital_chip(result):
    ctg = result.get("capital_to_grow")
    if not ctg:
        return None
    import top100_render
    band = ctg.get("band")
    if band == cee.CAPITAL_NOT_MEASURABLE:
        return (f"Capital to grow: not measurable ({_short_not_measurable_reason(ctg.get('reason') or '')})",
                top100_render._SHELF_CHIP_AWAITING)
    cents = ctg.get("main_cents")
    if cents is not None and cents < 0:
        text = f"Capital to grow: {band} (released capital)"
    elif cents is not None:
        text = f"Capital to grow: {band} ({round(cents)}c per $1)"
    else:
        text = f"Capital to grow: {band}"
    return (text, _band_colour(top100_render, _CAPITAL_BAND_COLOUR_KEYS.get(band)))


def _payback_chip(result):
    ctg = result.get("capital_to_grow") or {}
    if ctg.get("band") == cee.CAPITAL_NOT_MEASURABLE:
        # The Director's own spec - payback cascades with capital to
        # grow, so no separate chip is shown at all when that cascade
        # has already fired.
        return None
    payback = ctg.get("payback") or {}
    band = payback.get("band")
    if band in (None, cee.PAYBACK_NOT_MEASURABLE):
        return None
    import top100_render
    if band == cee.PAYBACK_TOO_EARLY:
        evidence = (ctg.get("growth") or {}).get("evidence")
        text = "Payback: Too early" + (f" \u00b7 {evidence}" if evidence else "")
        return (text, top100_render._SHELF_CHIP_AWAITING)
    if band == cee.PAYBACK_NOT_PAYING_BACK:
        return ("Payback: Not paying back", top100_render._SHELF_CHIP_AWAITING)
    years = payback.get("years")
    text = f"Payback: {band} ({years:.1f} yrs)" if years is not None else f"Payback: {band}"
    return (text, _band_colour(top100_render, _PAYBACK_BAND_COLOUR_KEYS.get(band)))


def _insider_chip(result):
    insider = result.get("insider")
    if not insider:
        return None
    import top100_render
    direction = insider.get("direction")
    if direction == "None":
        return ("Insider: None", top100_render._SHELF_CHIP_AWAITING)
    count = insider.get("count") or 0
    value_txt = _fmt_money_short(insider.get("total_value"), always_sign=True)
    text = f"Insider: {direction} ({count}, {value_txt})"
    colour = {
        "Buying": top100_render._SHELF_CHIP_QUALITY_EXCEPTION,
        "Selling": top100_render._SHELF_CHIP_DROP,
    }.get(direction, top100_render._SHELF_CHIP_AWAITING)
    return (text, colour)


def _ten_percent_chip(result):
    insider = result.get("insider") or {}
    tph = insider.get("ten_percent_holder")
    if not tph:
        return None
    import top100_render
    value_txt = _fmt_money_short(tph.get("total_value"), always_sign=True)
    return (f"10% holder: {tph.get('direction')} {value_txt}", top100_render._SHELF_CHIP_AWAITING)


_CHIP_BUILDERS = (_fixed_costs_chip, _capital_chip, _payback_chip, _insider_chip, _ten_percent_chip)


def card_extras_chip_row_html(ticker, lang=None):
    """TASK 138 PART C - ONE compact chip row for the Top 200 card,
    called from top100_render._render_row() right after the score-
    chips div. Returns "" (nothing rendered) when CARD_EXTRAS_LIVE is
    off and the viewer isn't the owner, this ticker has no stored
    result yet, or every individual chip happens to be empty for this
    ticker (e.g. unsupported market + both fixed costs/capital to
    grow not measurable)."""
    if not _card_extras_visible_to_current_viewer():
        return ""
    result = card_extras_store.get_result(ticker)
    if not result:
        return ""
    chips = [spec for fn in _CHIP_BUILDERS if (spec := fn(result))]
    if not chips:
        return ""
    import top100_render
    parts = [top100_render._shelf_chip_html(text, bg, border, color)
             for text, (bg, border, color) in chips]
    return "<div style='margin-top:6px;'>" + "".join(parts) + "</div>"


def _deep_dive_insider_html(result):
    insider = result.get("insider")
    if not insider:
        return ""
    if insider.get("direction") == "None":
        line = f"Insider ({cee.INSIDER_WINDOW_DAYS} days): None on file"
    else:
        value_txt = _fmt_money_short(insider.get("total_value"), always_sign=True)
        date_txt = insider.get("most_recent_date") or "-"
        source_txt = insider.get("source") or "-"
        line = (f"Insider ({cee.INSIDER_WINDOW_DAYS} days): {insider.get('direction')} "
                f"({insider.get('count') or 0}, {value_txt}), last {date_txt}, source {source_txt}")
    tph = insider.get("ten_percent_holder")
    if tph:
        tph_value = _fmt_money_short(tph.get("total_value"), always_sign=True)
        line += f"<br>10% holder: {tph.get('direction')} {tph_value}"
    return line


def _deep_dive_capital_html(result):
    ctg = result.get("capital_to_grow")
    if not ctg:
        return ""
    line = f"Capital to grow: {ctg.get('reason') or '-'}"
    first_half, second_half = ctg.get("first_half_cents"), ctg.get("second_half_cents")
    if first_half is not None and second_half is not None:
        line += f"<br>1st half {round(first_half)}c, 2nd half {round(second_half)}c"
        if ctg.get("trend"):
            line += f" ({ctg['trend']})"
    return line


def _deep_dive_payback_html(result):
    ctg = result.get("capital_to_grow") or {}
    payback = ctg.get("payback")
    if not payback or not payback.get("reason"):
        return ""
    return f"Payback: {payback['reason']}"


def _deep_dive_fixed_costs_html(result):
    label = result.get("fixed_costs_label")
    if not label:
        return ""
    reason = result.get("fixed_costs_reason") or ""
    return f"Fixed costs: {label} - {reason}" if reason else f"Fixed costs: {label}"


def growth_economics_scales_note_html():
    """The Deep Dive's own small grey scales note - NEVER shown on a
    card. Thresholds read straight from card_extras_engine's own named
    band-boundary constants (the SAME ones _capital_band_for_cents()/
    _payback_band_for_years() use to classify every result), never a
    hardcoded second copy that could drift from them."""
    low_min, medium_min = cee.CAPITAL_BAND_LOW_MIN_CENTS, cee.CAPITAL_BAND_MEDIUM_MIN_CENTS
    fast_min, moderate_min, slow_min, poor_min = (
        cee.PAYBACK_BAND_FAST_MIN_YEARS, cee.PAYBACK_BAND_MODERATE_MIN_YEARS,
        cee.PAYBACK_BAND_SLOW_MIN_YEARS, cee.PAYBACK_BAND_POOR_MIN_YEARS)
    return (
        "<span style='color:#8a94a6;font-size:11.5px;'>"
        f"Capital to grow per extra $1 of sales: Very low &lt;{low_min}c &middot; "
        f"Low {low_min}-{medium_min}c &middot; Medium {medium_min}c-$1 &middot; "
        f"High &gt;$1. Payback: Very fast &lt;{fast_min} yr &middot; "
        f"Fast {fast_min}-{moderate_min} &middot; Moderate {moderate_min}-{slow_min} &middot; "
        f"Slow {slow_min}-{poor_min} &middot; Poor &gt;{poor_min} &middot; "
        "Too early = heavy investment not yet producing."
        "</span>"
    )


def deep_dive_growth_economics_html(ticker, lang=None):
    """TASK 138 PART D - the Deep Dive "Growth economics" section
    body (heading rendered by the caller, same convention as every
    other Deep Dive section) - full stored sentences, plus the scales
    note (Deep Dive only). Returns {"visible": bool, "available": bool,
    "html": str}: `visible` is False when CARD_EXTRAS_LIVE is off and
    the viewer isn't the owner - the caller should render NOTHING AT
    ALL, not even the section heading, matching PART B's "owner only"
    rule (a non-owner shouldn't see this section exists). When
    `visible` is True but `available` is False (this ticker has no
    stored result yet), the caller shows the heading plus the
    Director's own "Card extras not available yet" caption; when both
    are True, `html` is the section body to render."""
    if not _card_extras_visible_to_current_viewer():
        return {"visible": False, "available": False, "html": ""}
    result = card_extras_store.get_result(ticker)
    if not result:
        return {"visible": True, "available": False, "html": ""}
    lines = [
        _deep_dive_fixed_costs_html(result),
        _deep_dive_capital_html(result),
        _deep_dive_payback_html(result),
        _deep_dive_insider_html(result),
    ]
    lines = [line for line in lines if line]
    if not lines:
        return {"visible": True, "available": False, "html": ""}
    body = "<br><br>".join(lines)
    body += "<br><br>" + growth_economics_scales_note_html()
    return {"visible": True, "available": True, "html": body}
