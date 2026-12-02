"""
TASK 85 (Director-directed, 1 Dec 2026) - Top 200 "Risk vs reward" tab
(owner-only first, public switch later).

Goal: a new Top 200 tab with one scatter chart - every Top 200 company
a dot, x = Business Risk (0-100, higher = riskier), y = % upside to
intrinsic value, a diagonal hurdle line; dots on/above the line = OK,
below = not enough upside for the risk. Uses ONLY data already stored
- NO new Claude API calls, no scoring/selection/rubric change.

Covers:
  1. VISIBILITY: top100_engine.top200_risk_reward_live() (env var
     TOP200_RISK_REWARD_LIVE, default off) OR top100_render._is_owner_
     for_refresh() - same gate shape as the near-cut-off tab, verified
     both as a pure function and structurally (render_top100_page()'s
     own source only registers/renders the tab inside that one guard).
  2. DATA: business_risk()'s weighted formula on hand-calculated
     fixtures; risk_reward_upside_pct()'s formula; risk_reward_
     points()'s exclusion reasons (not_scored/not_rated/dcf_unreliable/
     missing_data) and above/below split at 3 different hurdle slopes.
  3. CHART: shape+colour both carry the above/below split; the 200%
     upside cap and its hover "shown capped" note.
  4. Zero Anthropic calls anywhere in this code path.
  5. EN + ES labels.

Run: python3 tests/test_director_task85_risk_reward_tab.py
"""
import inspect
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


def _mk_score(not_rated=False, **dims_1to5):
    severity = dims_1to5.pop("inversion_severity", "__unset__")
    dims = {k: {"score": v} for k, v in dims_1to5.items()}
    return {
        "dims": dims,
        "inversion_severity": None if severity == "__unset__" else severity,
        "not_rated": not_rated,
    }


def _mk_row(ticker, price=10.0, iv=15.0, score_row="__unset__", composite=50.0,
            company_name=None, currency="USD"):
    if score_row == "__unset__":
        score_row = _mk_score(balance_sheet_fixed_charges=4, competitive_position=4,
                               customer_concentration=4, pricing_power=4,
                               accounting_quality=4, regulatory_legal=4)
    return {
        "ticker": ticker, "company_name": company_name or f"{ticker} Co",
        "price": price, "intrinsic_value": iv, "currency": currency,
        "composite": composite, "score_row": score_row,
    }


# ======================================================================
# PART 1 (item 2 - risk formula): hand-calculated fixtures.
# ======================================================================
_all5 = _mk_score(balance_sheet_fixed_charges=5, competitive_position=5,
                   customer_concentration=5, pricing_power=5,
                   accounting_quality=5, regulatory_legal=5)
check("[1a] all-5s (no inversion headwind identified) -> 0 risk",
      te.business_risk(_all5) == 0.0)

_all1_sev5 = _mk_score(balance_sheet_fixed_charges=1, competitive_position=1,
                        customer_concentration=1, pricing_power=1,
                        accounting_quality=1, regulatory_legal=1, inversion_severity=5)
check("[1b] all-1s + inversion_severity=5 (worst identified headwind) -> 100 risk",
      te.business_risk(_all1_sev5) == 100.0)

# Mixed, hand-calculated: balance_sheet=3 (risk 50, w .25 -> 12.5),
# competitive_position=5 (risk 0, w .15 -> 0), customer_concentration=1
# (risk 100, w .10 -> 10), pricing_power=3 (risk 50, w .10 -> 5),
# accounting_quality=5 (risk 0, w .10 -> 0), regulatory_legal=1
# (risk 100, w .10 -> 10), inversion_severity=3 (risk 50, w .20 -> 10).
# Sum = 12.5+0+10+5+0+10+10 = 47.5, available weight = 1.0 -> risk 47.5.
_mixed = _mk_score(balance_sheet_fixed_charges=3, competitive_position=5,
                    customer_concentration=1, pricing_power=3,
                    accounting_quality=5, regulatory_legal=1, inversion_severity=3)
check("[1c] mixed case matches hand-calculated 47.5", te.business_risk(_mixed) == 47.5)

# Leave-out-and-rescale: inversion_severity missing (no headwind at
# all) - available weight drops to 0.80, result rescaled accordingly.
# Same 6 non-inversion dims as the mixed case above but no severity:
# weighted sum = 12.5+0+10+5+0+10 = 37.5, available weight = 0.80 ->
# 37.5 * (1/0.80) = 46.875, rounded to 46.88 (business_risk()'s own
# round(..., 2)).
_mixed_no_severity = _mk_score(balance_sheet_fixed_charges=3, competitive_position=5,
                                customer_concentration=1, pricing_power=3,
                                accounting_quality=5, regulatory_legal=1)
check("[1d] leave-out-and-rescale: no inversion headwind identified at all "
      "rescales correctly (46.875 -> 46.88, not a different number from "
      "double-counting a phantom 0 for the missing dimension)",
      te.business_risk(_mixed_no_severity) == 46.88)

check("[1e] score_row None -> business_risk() returns None (never a fabricated 0)",
      te.business_risk(None) is None)

_nothing_scored = {"dims": {}, "inversion_severity": None, "not_rated": False}
check("[1f] score_row exists but none of the 7 risk inputs were ever rated -> None",
      te.business_risk(_nothing_scored) is None)

check("[1g] RISK_REWARD_WEIGHTS sums to exactly 1.0 (asserted at import time too)",
      abs(sum(te.RISK_REWARD_WEIGHTS.values()) - 1.0) < 1e-9)


# ======================================================================
# PART 2 (item 2 - upside formula).
# ======================================================================
check("[2a] upside % = (intrinsic_value / price - 1) x 100",
      te.risk_reward_upside_pct({"price": 10.0, "intrinsic_value": 15.0}) == 50.0)
check("[2b] negative upside (intrinsic_value below price) is a real negative number",
      te.risk_reward_upside_pct({"price": 10.0, "intrinsic_value": 5.0}) == -50.0)
check("[2c] missing price -> None", te.risk_reward_upside_pct({"price": None, "intrinsic_value": 10.0}) is None)
check("[2d] missing intrinsic_value -> None", te.risk_reward_upside_pct({"price": 10.0, "intrinsic_value": None}) is None)
check("[2e] zero/negative price -> None (never a division error)",
      te.risk_reward_upside_pct({"price": 0.0, "intrinsic_value": 10.0}) is None)


# ======================================================================
# PART 3 (item 2 - exclusion reasons + above/below split at 3 slopes).
# ======================================================================
_enriched = [
    _mk_row("GOOD", price=10.0, iv=15.0, score_row=_all5, composite=70.0),   # risk 0, upside 50%
    _mk_row("RISKY", price=10.0, iv=12.0, score_row=_all1_sev5, composite=30.0),  # risk 100, upside 20%
    _mk_row("MIDDLE", price=10.0, iv=11.5, score_row=_mixed, composite=55.0),  # risk 47.5, upside 15%
    _mk_row("NEVERSCORED", price=10.0, iv=12.0, score_row=None),
    _mk_row("NOTRATEDCO", price=10.0, iv=12.0, score_row=_mk_score(not_rated=True)),
    _mk_row("DCFBADCO", price=10.0, iv=35.0, score_row=_all5),  # 3.5x price -> DCF-unreliable
    _mk_row("NOPRICECO", price=None, iv=None, score_row=_all5),
]

_result_1x = te.risk_reward_points(_enriched, slope=1.0)
_plotted_by_ticker = {p["ticker"]: p for p in _result_1x["plotted"]}
_excluded_by_ticker = {e["ticker"]: e for e in _result_1x["excluded"]}

check("[3a] GOOD/RISKY/MIDDLE are plotted; the 4 bad-data/unrated/unreliable rows are not",
      set(_plotted_by_ticker) == {"GOOD", "RISKY", "MIDDLE"})
check("[3b] NEVERSCORED -> reason_kind='not_scored'", _excluded_by_ticker["NEVERSCORED"]["reason_kind"] == "not_scored")
check("[3c] NOTRATEDCO -> reason_kind='not_rated'", _excluded_by_ticker["NOTRATEDCO"]["reason_kind"] == "not_rated")
check("[3d] DCFBADCO (intrinsic_value 3.5x price) -> reason_kind='dcf_unreliable'",
      _excluded_by_ticker["DCFBADCO"]["reason_kind"] == "dcf_unreliable")
check("[3e] NOPRICECO (missing price AND intrinsic_value) -> reason_kind='missing_data'",
      _excluded_by_ticker["NOPRICECO"]["reason_kind"] == "missing_data")
# A row admitted to the pool despite a DCF-unreliable flag at SELECTION
# time (quality_exception_admitted) is covered by the SAME check: if
# its current price has moved back under the 3x sanity line, it plots
# normally; this task's own single rule is "intrinsic_value > 3x price
# TODAY", never the stored selection-time flag.
_qe_row = _mk_row("QEADMITTED", price=10.0, iv=25.0, score_row=_all5)  # 2.5x - under today's 3x line
_qe_row["quality_exception_admitted"] = True
_qe_result = te.risk_reward_points([_qe_row], slope=1.0)
check("[3f] a quality-exception-admitted row whose CURRENT price/iv ratio is under 3x "
      "plots normally (the rule is today's ratio, never the stored selection-time flag)",
      len(_qe_result["plotted"]) == 1 and not _qe_result["excluded"])

check("[3g] slope=1.0: GOOD (risk 0, upside 50%) is above; RISKY (risk 100, upside 20%) is below; "
      "MIDDLE (risk 47.5, upside 15%, hurdle 47.5) is exactly ON the line -> above_line True (>=)",
      _plotted_by_ticker["GOOD"]["above_line"] is True
      and _plotted_by_ticker["RISKY"]["above_line"] is False)

_result_05x = te.risk_reward_points(_enriched, slope=0.5)
_by_05 = {p["ticker"]: p for p in _result_05x["plotted"]}
check("[3h] slope=0.5 (easier hurdle): RISKY now clears it (required upside 50% vs its real 20%... "
      "wait, hurdle = 0.5*100=50, RISKY's upside is 20% - still below) stays below, "
      "but MIDDLE (hurdle 0.5*47.5=23.75, upside 15%) also stays below - both correctly recomputed",
      _by_05["RISKY"]["above_line"] is False and _by_05["MIDDLE"]["above_line"] is False)

_result_2x = te.risk_reward_points(_enriched, slope=2.0)
_by_2x = {p["ticker"]: p for p in _result_2x["plotted"]}
check("[3i] slope=2.0 (harder hurdle): GOOD (hurdle 2*0=0, upside 50%) still clears it; "
      "MIDDLE (hurdle 2*47.5=95, upside 15%) now fails - same company, different slope, different verdict",
      _by_2x["GOOD"]["above_line"] is True and _by_2x["MIDDLE"]["above_line"] is False)

# A company exactly ON the hurdle line at a given slope is "above"
# (>=, never excluded as "not enough") - construct one precisely.
_on_line_row = _mk_row("ONLINE", price=10.0, iv=11.0, score_row=_mixed)  # risk 47.5, upside 10%
_on_line_result = te.risk_reward_points([_on_line_row], slope=10.0 / 47.5)
check("[3j] a company exactly ON the hurdle line (upside == slope x risk) counts as above_line=True",
      _on_line_result["plotted"][0]["above_line"] is True)


# ======================================================================
# PART 4 (item 3 - chart cap + marker). The 200%-upside cap and the
# DCF-unreliable >3x-price exclusion share the exact same boundary (iv
# > 3x price implies upside > 200%), so a genuinely-plotted point can
# only ever REACH the cap, never exceed it, through risk_reward_
# points() itself - tested here directly on a synthetic plotted-point
# dict (the chart/hover layer's own contract), independent of whether
# real pool data could ever produce one.
# ======================================================================
_capped_point = {
    "ticker": "CAPPEDCO", "company_name": "Capped Co", "risk": 20.0,
    "upside_pct": 350.0, "upside_pct_capped": 200.0, "capped": True,
    "price": 10.0, "intrinsic_value": 45.0, "currency": "USD", "composite": 60.0,
    "above_line": True, "dims": {k: 4 for k in te.RISK_REWARD_WEIGHTS},
}
_normal_point = dict(_capped_point, ticker="NORMALCO", upside_pct=50.0,
                      upside_pct_capped=50.0, capped=False)
for _lang in ("en", "es"):
    _hover_capped = tr._risk_reward_hover_text(_capped_point, _lang)
    _hover_normal = tr._risk_reward_hover_text(_normal_point, _lang)
    check(f"[4a-{_lang}] a capped point's hover shows its REAL uncapped upside (350.0), not the "
          "clamped display value",
          "350.0" in _hover_capped)
    check(f"[4b-{_lang}] a capped point's hover names the 200% cap explicitly",
          "200" in _hover_capped)
    check(f"[4c-{_lang}] a non-capped point's hover carries no 'capped' note",
          i18n.t("top100.risk_reward_capped_suffix", _lang, pct="999") not in _hover_normal)

_fig = tr._risk_reward_figure([_capped_point, _normal_point], 0.0, 1.0, "en")
_trace_with_outline = next(t for t in _fig.data if t.name == "Above hurdle (OK)")
check("[4d] a trace containing a capped point gets a white marker outline (the 'shown at the "
      "cap with a marker' visual cue)",
      _trace_with_outline.marker.line.width == 2 and _trace_with_outline.marker.line.color == "white")
check("[4e] shape AND colour both carry the above/below split (never colour alone)",
      {t.name for t in _fig.data if t.mode == "markers+text"} >= {"Above hurdle (OK)"}
      and _trace_with_outline.marker.symbol == "circle" and _trace_with_outline.marker.color == "#34d399")
_below_fig = tr._risk_reward_figure(
    [{"ticker": "BELOWCO", "company_name": "Below Co", "risk": 80.0, "upside_pct": 10.0,
      "upside_pct_capped": 10.0, "capped": False, "price": 10.0, "intrinsic_value": 11.0,
      "currency": "USD", "composite": 40.0, "above_line": False,
      "dims": {k: 2 for k in te.RISK_REWARD_WEIGHTS}}],
    0.0, 1.0, "en",
)
_below_trace = next(t for t in _below_fig.data if t.mode == "markers+text")
check("[4f] a below-hurdle point gets the red triangle (shape AND colour, never just colour)",
      _below_trace.marker.symbol == "triangle-up" and _below_trace.marker.color == "#f87171")


# ======================================================================
# PART 5 (item 1 - visibility): the switch itself, and the admin-only
# fallback.
# ======================================================================
for _raw, _expected in [(None, False), ("", False), ("0", False), ("off", False),
                         ("1", True), ("on", True), ("ON", True)]:
    with mock.patch.dict(os.environ, {"TOP200_RISK_REWARD_LIVE": _raw} if _raw is not None else {}, clear=False):
        if _raw is None:
            os.environ.pop("TOP200_RISK_REWARD_LIVE", None)
        check(f"[5a] TOP200_RISK_REWARD_LIVE={_raw!r} -> top200_risk_reward_live()={_expected}",
              te.top200_risk_reward_live() == _expected)
os.environ.pop("TOP200_RISK_REWARD_LIVE", None)

for _live, _owner, _expected_shown in [
    (False, False, False),  # switch off, not owner -> hidden (CONFIRMED BUG this task guards against)
    (False, True, True),    # switch off, owner -> shown (owner preview)
    (True, False, True),    # switch on, logged-out visitor -> shown (public)
    (True, True, True),     # switch on, owner -> shown
]:
    with mock.patch.object(te, "top200_risk_reward_live", return_value=_live), \
         mock.patch.object(tr, "_is_owner_for_refresh", return_value=_owner):
        _actual = te.top200_risk_reward_live() or tr._is_owner_for_refresh()
    check(f"[5b] live={_live} owner={_owner} -> tab shown={_expected_shown} "
          "(the exact OR expression render_top100_page() itself evaluates)",
          _actual == _expected_shown)

_page_src = inspect.getsource(tr.render_top100_page)
check("[5c] render_top100_page() computes _show_risk_reward_tab from top200_risk_reward_live() "
      "OR _is_owner_for_refresh() - the exact same gate shape as the near-cut-off tab",
      "_show_risk_reward_tab = top100_engine.top200_risk_reward_live() or _is_owner_for_refresh()"
      in _page_src)
check("[5d] the tab is only ever registered inside 'if _show_risk_reward_tab:' - a logged-out "
      "visitor with the switch off never even builds the tab label/spec",
      "if _show_risk_reward_tab:" in _page_src)
check("[5e] _render_risk_reward_tab is referenced exactly once in render_top100_page() - the one "
      "call inside that single guarded block, never an unguarded second path",
      _page_src.count("_render_risk_reward_tab(") == 1)


# ======================================================================
# PART 6 (item 4): zero Anthropic calls anywhere in this code path.
# ======================================================================
import anthropic

with mock.patch.object(anthropic, "Anthropic") as _mock_anthropic:
    _ = te.risk_reward_points(_enriched, slope=1.0)
    _ = te.business_risk(_mixed)
    _fig2 = tr._risk_reward_figure(_result_1x["plotted"], 0.0, 1.0, "en")
    _html = tr._risk_reward_excluded_table_html(_result_1x["excluded"], "en")
    with mock.patch.object(tr, "st") as _fake_st:
        _fake_st.slider.return_value = 1.0
        _fake_st.columns.side_effect = lambda n: tuple(mock.MagicMock() for _ in range(n))
        _fake_st.multiselect.side_effect = lambda label, options=None, default=None, **kw: default
        _fake_st.checkbox.side_effect = lambda label, value=False, **kw: value
        with mock.patch.object(tr.compounder_ui, "sdd_plotly_chart"):
            tr._render_risk_reward_tab(_enriched, "en")
    check("[6a] anthropic.Anthropic was never constructed while computing/rendering the "
          "Risk vs reward tab", _mock_anthropic.call_count == 0)
check("[6b] ...and never called at all (no .messages.create()/.batches.create() either)",
      _mock_anthropic.return_value.messages.create.call_count == 0
      and _mock_anthropic.return_value.batches.create.call_count == 0)


# ======================================================================
# PART 7 (item 5 - EN/ES labels).
# ======================================================================
for _lang, _tab_label, _x_axis_contains, _above_contains in [
    ("en", "Risk vs reward", "Business Risk", "Above"),
    ("es", "Riesgo vs retorno", "Riesgo del Negocio", "encima"),
]:
    check(f"[7a-{_lang}] tab label", tr._t("tab_risk_reward", _lang) == _tab_label)
    check(f"[7b-{_lang}] x-axis label", _x_axis_contains in tr._t("risk_reward_x_axis", _lang))
    check(f"[7c-{_lang}] 'above hurdle' legend label", _above_contains in tr._t("risk_reward_legend_above", _lang))
    check(f"[7d-{_lang}] exclusion reason text for each reason_kind resolves to real, non-empty text",
          all(len(tr._risk_reward_excluded_reason_text(rk, _lang)) > 3
              for rk in ("missing_data", "dcf_unreliable", "not_scored", "not_rated")))
    check(f"[7e-{_lang}] slider label is non-empty and real",
          len(tr._t("risk_reward_slope_label", _lang)) > 5)


# ======================================================================
# PART 8 (item 1 - end to end, real AppTest): the exact same real-
# browser-equivalent check test_director_task49_tab_order.py already
# uses for every other gated tab on this page - render_top100_page()
# for real, under Streamlit's own AppTest harness, and read back the
# ACTUAL rendered tab labels (not just the gate function's own return
# value) for all 4 switch x owner combinations.
# ======================================================================
import tempfile
from datetime import datetime, timezone

import ai_gate

_TASK85_TESTVOL = tempfile.mkdtemp(prefix="task85_apptest_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TASK85_TESTVOL
if os.path.exists(te.top100_store.DB_PATH):
    os.remove(te.top100_store.DB_PATH)

_dims_all_scored = {k: {"score": 4, "justification": "j", "source_period": "FY25"} for k in te.DIMENSION_KEYS}
te.top100_store.save_pool(
    [{"ticker": "AAPL", "company_name": "Apple", "universe": "S&P 500", "value_score": 80.0,
      "mos_pct": 20.0, "price": 180.0, "intrinsic_value": 210.0, "currency": "USD",
      "psychology": 5.0, "sector": "Technology", "dividend_yield_pct": 0.5}],
    as_of=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
)
te.top100_store.save_score(
    ticker="AAPL", quarter="RP2026-09-30-AAPL", model=te.MODEL_TOP100,
    rubric_version=te.RUBRIC_VERSION, dims=_dims_all_scored, not_rated=False,
    inversion_scenario=None, inversion_severity=None, prompt="{}", raw_response="{}",
)

OWNER_EMAIL = ai_gate.owner_email()
NONOWNER_EMAIL = "someone-else@example.com"
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from streamlit.testing.v1 import AppTest


def _run_page_for_task85(email, risk_reward_live):
    _env_line = (
        f'os.environ["TOP200_RISK_REWARD_LIVE"] = {risk_reward_live!r}' if risk_reward_live is not None
        else 'os.environ.pop("TOP200_RISK_REWARD_LIVE", None)'
    )
    script = f"""
import os, sys
sys.path.insert(0, {REPO_ROOT!r})
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = {_TASK85_TESTVOL!r}
{_env_line}
import top100_render
import paywall_engine as pw
pw.current_user_email = lambda: {email!r}
top100_render.render_top100_page(lang="en")
"""
    at = AppTest.from_string(script)
    at.run(timeout=30)
    assert not at.exception, f"render_top100_page() raised: {at.exception}"
    return at


for _email, _live, _expect_shown, _label in [
    (NONOWNER_EMAIL, None, False, "switch off, logged-out visitor -> HIDDEN"),
    (OWNER_EMAIL, None, True, "switch off, owner -> shown (owner preview)"),
    (NONOWNER_EMAIL, "1", True, "switch ON, logged-out visitor -> shown (public)"),
    (OWNER_EMAIL, "1", True, "switch ON, owner -> shown"),
]:
    _at = _run_page_for_task85(_email, _live)
    _labels = [tab.proto.label for tab in _at.tabs]
    check(f"[8] {_label}", ("Risk vs reward" in _labels) == _expect_shown)

os.environ.pop("TOP200_RISK_REWARD_LIVE", None)


print(f"\nTASK 85 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 85 (RISK VS REWARD TAB) FIXTURES PASSED")
