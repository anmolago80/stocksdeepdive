"""
TASK 88 (Director-directed, owner feedback on a screen recording, 2 Dec
2026) - Risk vs reward chart: smaller, see-through hover box.

The owner's own feedback: "the hover box is too big and covers other
dots." Display-only on top of TASK 85/86/87. No change to the chart's
data, labels, ranked table, sliders, filters, gate, or any formula.

Covers:
  1. top100_render._risk_reward_hover_text() keeps ONLY 7 lines, in
     this fixed order: ticker (bold), company name, Business Risk, %
     upside to intrinsic value (with the existing "capped" suffix
     when it applies), Price, Intrinsic Value, Research Score (only
     when present) - fewer than 7 only when company name or Research
     Score is missing on this point. The 7 risk-input lines, the
     Headwind line, and the holding/watchlist tag line (TASK 86) are
     all gone - the tag is already in the ranked table (TASK 86/87).
  2. Every trace's own `hoverlabel` (fig.add_trace(..., hoverlabel=))
     uses a bgcolor at <1.0 alpha (semi-transparent, ~60% of that same
     trace's own colour), a thin, also semi-transparent border, 11px
     font, left alignment.
  3. EN + ES.

Run: python3 tests/test_director_task88_hover_box.py
"""
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task88_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

passed = 0
failed = 0


def check(label, condition):
    global passed, failed
    if condition:
        passed += 1
        print(f"  OK: {label}")
    else:
        failed += 1
        print(f"  FAIL: {label}")


import i18n
import top100_engine as te
import top100_render as tr

if os.path.exists(te.top100_store.DB_PATH):
    os.remove(te.top100_store.DB_PATH)


def _mk_point(**overrides):
    base = {
        "ticker": "AAPL", "company_name": "Apple", "risk": 42.0,
        "upside_pct": 55.0, "upside_pct_capped": 55.0, "capped": False,
        "price": 180.0, "intrinsic_value": 210.0, "currency": "USD",
        "composite": 60.0, "above_line": True,
        "dims": {k: 4 for k in te.RISK_REWARD_WEIGHTS},
        "hurdle": 40.0, "above_by": 15.0, "value_score": 70.0,
        "current_headwind": None,
    }
    base.update(overrides)
    return base


def _t(key, lang):
    return i18n.t(f"top100.{key}", lang)


# ======================================================================
# PART 1 (item 1): exactly 7 lines, right content, right order.
# ======================================================================
for _lang in ("en", "es"):
    _p = _mk_point()
    _hover = tr._risk_reward_hover_text(_p, _lang)
    _lines = _hover.split("<br>")
    check(f"[1a-{_lang}] hover has exactly 7 lines when company name and Research Score are "
          "both present", len(_lines) == 7)
    check(f"[1b-{_lang}] line 1 is the bold ticker", _lines[0] == "<b>AAPL</b>")
    check(f"[1c-{_lang}] line 2 is the company name", _lines[1] == "Apple")
    check(f"[1d-{_lang}] line 3 is Business Risk (42.0)",
          _t("risk_reward_x_axis", _lang) in _lines[2] and "42.0" in _lines[2])
    check(f"[1e-{_lang}] line 4 is % upside to intrinsic value (55.0%)",
          _t("risk_reward_y_axis", _lang) in _lines[3] and "55.0%" in _lines[3])
    check(f"[1f-{_lang}] line 5 is Price (180.00)",
          _t("col_price", _lang) in _lines[4] and "180.00" in _lines[4])
    check(f"[1g-{_lang}] line 6 is Intrinsic Value (210.00)",
          _t("col_intrinsic_value", _lang) in _lines[5] and "210.00" in _lines[5])
    check(f"[1h-{_lang}] line 7 is Research Score (60.0)",
          _t("col_research_score", _lang) in _lines[6] and "60.0" in _lines[6])


# ======================================================================
# PART 2 (item 1): fewer lines only when company name or Research
# Score is missing - never for any other reason.
# ======================================================================
_no_name = tr._risk_reward_hover_text(_mk_point(company_name=None), "en")
check("[2a] with no company_name, the hover is exactly 6 lines (name line dropped)",
      len(_no_name.split("<br>")) == 6)
check("[2b] the ticker is still the first line", _no_name.split("<br>")[0] == "<b>AAPL</b>")

_no_research = tr._risk_reward_hover_text(_mk_point(composite=None), "en")
check("[2c] with no composite (Research Score), the hover is exactly 6 lines "
      "(Research Score line dropped)", len(_no_research.split("<br>")) == 6)
check("[2d] Intrinsic Value is still the last line when Research Score is missing",
      _t("col_intrinsic_value", "en") in _no_research.split("<br>")[-1])

_neither = tr._risk_reward_hover_text(_mk_point(company_name=None, composite=None), "en")
check("[2e] with BOTH missing, the hover is exactly 5 lines",
      len(_neither.split("<br>")) == 5)


# ======================================================================
# PART 3 (item 1): the capped suffix is still shown when a point is
# capped - TASK 88 only removes lines, never touches this one.
# ======================================================================
_capped_point = _mk_point(upside_pct=350.0, upside_pct_capped=200.0, capped=True)
_normal_point = _mk_point(upside_pct=55.0, upside_pct_capped=55.0, capped=False)
for _lang in ("en", "es"):
    _hover_capped = tr._risk_reward_hover_text(_capped_point, _lang)
    _hover_normal = tr._risk_reward_hover_text(_normal_point, _lang)
    check(f"[3a-{_lang}] a capped point's hover shows the real, uncapped upside (350.0)",
          "350.0" in _hover_capped)
    check(f"[3b-{_lang}] a capped point's hover names the 200% cap explicitly",
          "200" in _hover_capped)
    check(f"[3c-{_lang}] a non-capped point's hover carries no 'capped' note",
          i18n.t("top100.risk_reward_capped_suffix", _lang, pct="999") not in _hover_normal)
    check(f"[3d-{_lang}] the capped hover is still exactly 7 lines (the suffix is appended "
          "to the existing upside line, never its own line)",
          len(_hover_capped.split("<br>")) == 7)


# ======================================================================
# PART 4 (item 1): no risk-input / Headwind / tag text anywhere in the
# hover, even when the point data would have produced one pre-TASK-88.
# ======================================================================
_dim_label_keys = [
    "dim_balance_sheet_fixed_charges", "col_severity", "dim_competitive_position",
    "dim_customer_concentration", "dim_pricing_power", "dim_accounting_quality",
    "dim_regulatory_legal",
]
_point_full = _mk_point(current_headwind="Rising input costs")
for _lang in ("en", "es"):
    _hover = tr._risk_reward_hover_text(_point_full, _lang)
    check(f"[4a-{_lang}] none of the 7 risk-input dimension labels appear in the hover",
          all(_t(k, _lang) not in _hover for k in _dim_label_keys))
    check(f"[4b-{_lang}] the Headwind label never appears", _t("risk_reward_headwind_label", _lang) not in _hover)
    check(f"[4c-{_lang}] the raw headwind text never appears either",
          "Rising input costs" not in _hover)
    check(f"[4d-{_lang}] the holding/watchlist tag text never appears in the hover "
          "(it lives in the ranked table instead)",
          _t("risk_reward_tag_holding", _lang) not in _hover
          and _t("risk_reward_tag_watchlist", _lang) not in _hover)


# ======================================================================
# PART 5 (item 2): hoverlabel on every trace - alpha < 1, font 11, left
# aligned, border present.
# ======================================================================
_above_pt = _mk_point(ticker="ABOVE", above_line=True, hurdle=40.0, above_by=15.0)
_below_pt = _mk_point(ticker="BELOW", above_line=False, hurdle=80.0, above_by=-10.0)
_fig = tr._risk_reward_figure([_above_pt, _below_pt], 0.0, 1.0, "en")
check("[5-sanity] the figure has at least 3 traces (above, below, hurdle line)",
      len(_fig.data) >= 3)


def _rgba_alpha(rgba_str):
    m = re.match(r"rgba\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*([\d.]+)\s*\)", rgba_str)
    return float(m.group(1)) if m else None


for _trace in _fig.data:
    _hl = _trace.hoverlabel
    check(f"[5a-{_trace.name}] hoverlabel is set on this trace", _hl is not None)
    if _hl is None:
        continue
    _alpha = _rgba_alpha(_hl.bgcolor or "")
    check(f"[5b-{_trace.name}] hoverlabel.bgcolor is an rgba() string with alpha < 1.0 "
          f"(got {_hl.bgcolor!r})", _alpha is not None and _alpha < 1.0)
    _border_alpha = _rgba_alpha(_hl.bordercolor or "")
    check(f"[5c-{_trace.name}] hoverlabel.bordercolor is also a semi-transparent rgba() "
          f"(got {_hl.bordercolor!r})", _border_alpha is not None and _border_alpha < 1.0)
    check(f"[5d-{_trace.name}] hoverlabel.font.size == 11", _hl.font.size == 11)
    check(f"[5e-{_trace.name}] hoverlabel.align == 'left'", _hl.align == "left")

check("[5f] the hex->rgba helper round-trips a known colour correctly",
      tr._risk_reward_hex_to_rgba("#34d399", 0.6) == "rgba(52,211,153,0.6)")


# ======================================================================
# PART 6: nothing else about the chart/table/gate changed - a quick
# smoke check that the figure still carries the hurdle line, shapes,
# and that the ranked table/column_config functions are untouched.
# ======================================================================
check("[6a] the hurdle line trace is still present (by name)",
      any(t.name == i18n.t("top100.risk_reward_hurdle_label", "en") for t in _fig.data))
_df = tr._risk_reward_dataframe([_above_pt, _below_pt], "en")
check("[6b] _risk_reward_dataframe() (TASK 87) is unaffected - still returns both rows",
      len(_df) == 2)
check("[6c] value_score is still a real column", "value_score" in _df.columns)


print(f"\nTASK 88 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 88 (RISK VS REWARD HOVER BOX) FIXTURES PASSED")
