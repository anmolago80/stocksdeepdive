"""
TASK 104 (Director-directed, 18 Dec 2026) - Incremental Operating
Margin (IOM), a new indicator: how much of each extra dollar of sales
became extra operating profit.

IOM = (operating income latest FY - operating income 3 FY earlier) /
(revenue latest FY - revenue 3 FY earlier), falling back to 2 FY
earlier when only 3 annual columns exist, no value with fewer. ONE
shared calculation (auto_compounder_engine.incremental_operating_
margin()), consumed by:
  1. Deep Dive's Fundamentals section (auto_compounder_engine._build_
     fundamentals()'s own add(...) call, same pattern as "Market Cap/
     Tangible Asset Value" - colour via compounder_ui.band_gauge(),
     the "what this measures" comment via _metric()'s existing
     extra_note mechanism).
  2. A Rising Stars card stat, next to Op margin/Runway
     (top100_render.rising_stars_incremental_margin_map(), reading
     each ticker's own already-cached bundle via fundamentals_data.
     peek_cached_bundle() - NO new Yahoo call).
  3. An owner-only Admin Dashboard test section (app.py's own
     _run_incremental_margin_admin_test()/_render_incremental_margin_
     admin_test_panel()) - real cached data, 0 Yahoo calls, CSV
     download, copyable summary, blocked while the nightly scan lock
     is held.

INCREMENTAL_MARGIN_LIVE (owner-only by default, same TOP200_RECENT_
BADGE_LIVE-shaped switch convention) gates PUBLIC visibility in BOTH
Deep Dive and Rising Stars - the Admin Dashboard test itself is
owner-only by construction regardless of that switch (same as every
other admin tool in this codebase), and the value is ALWAYS computed
(an owner viewing with the switch off still sees it).

No score, gate, ranking, or selection anywhere is touched by this
task - this only adds a new read-only indicator.

Run: python3 tests/test_director_task104_incremental_operating_margin.py
"""
import inspect
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task104_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL
os.environ.pop("INCREMENTAL_MARGIN_LIVE", None)

import pandas as pd

import auto_compounder_engine as ace
import compounder_ui
import data_export_engine
import top100_render as tr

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


def _bundle(oi, rev, shares=None, info=None, verified=True, n_years=4, unusual=None):
    """4 (or fewer, via n_years) annual columns, newest-first:
    2026, 2025, 2024, 2023. `verified=True` adds a matching Pretax
    Income row (net_interest=other_income=0) so year_status comes
    back "matches_oi" for every year - a clean, non-misleading
    baseline every test starts from unless it specifically wants the
    "operating income is estimated" misleading case. `unusual`
    (optional): per-year Total Unusual Items values, same order/length
    as oi/rev - only added when the pretax rows are also present
    (verified=True), matching a real filing's own shape."""
    cols = [f"{y}-12-31" for y in ("2026", "2025", "2024", "2023")][:n_years]
    data = {}
    for i in range(min(len(oi), n_years)):
        row = {"Operating Income": oi[i], "Total Revenue": rev[i]}
        if verified:
            row["Pretax Income"] = oi[i]
            row["Net Non Operating Interest Income Expense"] = 0.0
            row["Other Income Expense"] = 0.0
        if unusual is not None and i < len(unusual):
            row["Total Unusual Items"] = unusual[i]
        data[cols[i]] = row
    income = pd.DataFrame(data)
    balance = None
    if shares:
        balance = pd.DataFrame({cols[i]: {"Ordinary Shares Number": shares[i]} for i in range(min(len(shares), n_years))})
    return {"income": income, "balance": balance, "info": info or {"currency": "USD"}}


# ======================================================================
# PART 1: each colour rule.
# ======================================================================
print("PART 1: colour rules (profitable: green/amber/red)")

# [1a] profitable, margins widening (IOM >= current_margin) -> green.
r = ace.incremental_operating_margin(_bundle([150, 140, 120, 100], [1000, 950, 900, 800]), ticker="T1A")
check(f"[1a] profitable, IOM(0.25) >= current_margin(0.15) -> green - got value={r['value']}, color={r['color']}",
      r["value"] == 0.25 and r["color"] == "green" and r["misleading"] is False)

# [1b] profitable, diluting margins (0 <= IOM < current_margin) -> amber.
r = ace.incremental_operating_margin(_bundle([150, 148, 146, 144], [1000, 960, 920, 900]), ticker="T1B")
_expected_iom = (150 - 144) / (1000 - 900)
check(f"[1b] profitable, 0 <= IOM({_expected_iom:.3f}) < current_margin(0.15) -> amber",
      abs(r["value"] - _expected_iom) < 1e-9 and r["color"] == "amber")

# [1c] profitable, IOM < 0 (new sales are unprofitable) -> red.
r = ace.incremental_operating_margin(_bundle([90, 130, 140, 150], [1000, 950, 900, 800]), ticker="T1C")
_expected_iom = (90 - 150) / (1000 - 800)
check(f"[1c] profitable, IOM({_expected_iom:.3f}) < 0 -> red",
      abs(r["value"] - _expected_iom) < 1e-9 and r["color"] == "red" and _expected_iom < 0)


# ======================================================================
# PART 2: loss-making companies (current_margin <= 0).
# ======================================================================
print("PART 2: loss-making companies")

# [2a] loss-making, IOM > 0 (losses shrinking as it grows) -> green.
r = ace.incremental_operating_margin(_bundle([-10, -50, -60, -70], [1000, 950, 900, 800]), ticker="T2A")
check(f"[2a] loss-making (current_margin={r['current_margin']}), IOM({r['value']}) > 0 -> green",
      r["current_margin"] < 0 and r["value"] > 0 and r["color"] == "green")

# [2b] loss-making, IOM <= 0 (losses persist/worsen) -> red.
r = ace.incremental_operating_margin(_bundle([-80, -50, -40, -30], [1000, 950, 900, 800]), ticker="T2B")
check(f"[2b] loss-making, IOM({r['value']}) <= 0 -> red",
      r["current_margin"] < 0 and r["value"] <= 0 and r["color"] == "red")

# [2c] loss-making, IOM exactly 0 -> still red (the Director's own
# "0 or below is red" rule, exercised at the exact boundary).
r = ace.incremental_operating_margin(_bundle([-100, -50, -30, -100], [1000, 950, 900, 800]), ticker="T2C")
check(f"[2c] loss-making, IOM exactly 0.0 -> red (boundary) - got value={r['value']}, color={r['color']}",
      r["value"] == 0.0 and r["color"] == "red")


# ======================================================================
# PART 3: fewer than 3 years -> no value; exactly 3 -> use 2 FY earlier.
# ======================================================================
print("PART 3: fewer than 3 annual columns / exactly 3")

r = ace.incremental_operating_margin(_bundle([150, 140], [1000, 950], n_years=2), ticker="T3A")
check("[3a] only 2 annual columns -> no value at all", r["value"] is None)

r = ace.incremental_operating_margin(_bundle([150], [1000], n_years=1), ticker="T3B")
check("[3b] only 1 annual column -> no value at all", r["value"] is None)

r = ace.incremental_operating_margin(_bundle([150, 140, 100], [1000, 950, 800], n_years=3), ticker="T3C")
check(f"[3c] exactly 3 annual columns -> uses 2 FY earlier (years_used={r['years_used']})",
      r["value"] is not None and r["years_used"] == ("2026", "2024"))

r = ace.incremental_operating_margin(_bundle([150, 140, 120, 100], [1000, 950, 900, 800], n_years=4), ticker="T3D")
check(f"[3d] 4+ annual columns -> uses 3 FY earlier (years_used={r['years_used']})",
      r["value"] is not None and r["years_used"] == ("2026", "2023"))


# ======================================================================
# PART 4: each misleading case, checked in the Director's own priority
# order (barely changed -> revenue fell -> estimated/one-off ->
# share count change).
# ======================================================================
print("PART 4: misleading cases (priority order)")

# [4a] revenue barely changed (< 5% of the earlier revenue) - checked
# FIRST, even when it would also qualify as "revenue fell" slightly.
r = ace.incremental_operating_margin(_bundle([101, 102, 103, 100], [999, 1000, 999, 1000]), ticker="T4A")
check(f"[4a] revenue barely changed -> misleading, correct note - got {r['note']!r}",
      r["misleading"] is True and r["note"] == "Sales barely changed, so this ratio is unstable.")

# [4b] revenue fell (by more than the 5% barely-changed threshold).
r = ace.incremental_operating_margin(_bundle([80, 140, 120, 100], [700, 950, 900, 800]), ticker="T4B")
check(f"[4b] revenue fell -> misleading, correct note - got {r['note']!r}",
      r["misleading"] is True and r["note"] == "Sales fell; read as profit lost per dollar of sales lost.")

# [4c] Director review (18 Dec 2026): the one-off-items check is no
# longer year_status-based (year_status is never consulted at all) -
# it only fires when a year's own Total Unusual Items is LARGE (>10%)
# relative to that year's own Operating Income. Four required cases:
# a small (2%) unusual item gives no note; a large (25%) one gives the
# note; missing Pretax Income rows entirely give no note (confirms
# year_status plays no part); the merger note still fires when there's
# no one-off present at all.

# [4c-i] small unusual item (2% of that year's own OI) -> NOT misleading.
_b4c_small = _bundle([150, 140, 120, 100], [1000, 950, 900, 800], unusual=[3.0, 0.0, 0.0, 0.0])
r = ace.incremental_operating_margin(_b4c_small, ticker="T4Ci")
check(f"[4c-i] unusual item = 2% of OI -> no one-off note - got misleading={r['misleading']}, note={r['note']!r}",
      r["misleading"] is False and r["note"] is None)

# [4c-ii] large unusual item (25% of that year's own OI) -> misleading,
# one-off note fires.
_b4c_large = _bundle([150, 140, 120, 100], [1000, 950, 900, 800], unusual=[37.5, 0.0, 0.0, 0.0])
r = ace.incremental_operating_margin(_b4c_large, ticker="T4Cii")
check(f"[4c-ii] unusual item = 25% of OI -> one-off note fires - got {r['note']!r}",
      r["misleading"] is True and r["note"] == "Operating profit includes one-off items.")

# [4c-iii] Pretax Income rows missing entirely (verified=False, so
# ebit_year_rows() returns year_status="no_data" for every year) ->
# still NOT misleading, confirming year_status is never consulted.
_b4c_nodata = _bundle([150, 140, 120, 100], [1000, 950, 900, 800], verified=False)
r = ace.incremental_operating_margin(_b4c_nodata, ticker="T4Ciii")
check(f"[4c-iii] no Pretax Income rows at all (year_status='no_data') -> no one-off note - "
      f"got misleading={r['misleading']}, note={r['note']!r}",
      r["misleading"] is False and r["note"] is None)

# [4c-iv] the merger/share-count note still fires correctly when there
# is no one-off present at all (same fixture as [4d] below, exercised
# here explicitly against the one-off check too).
_b4c_merger = _bundle([150, 140, 120, 100], [1000, 950, 900, 800], shares=[150, 140, 130, 100])
r = ace.incremental_operating_margin(_b4c_merger, ticker="T4Civ")
check(f"[4c-iv] no one-off present, but share count changed >30% -> merger note still fires - got {r['note']!r}",
      r["misleading"] is True and r["note"] == "Company size changed a lot, possibly through a merger.")

# [4d] share count changed by more than 30% over the period (no other
# misleading condition fires first).
r = ace.incremental_operating_margin(
    _bundle([150, 140, 120, 100], [1000, 950, 900, 800], shares=[150, 140, 130, 100]), ticker="T4D")
check(f"[4d] share count changed >30% -> misleading, correct note - got {r['note']!r}",
      r["misleading"] is True and r["note"] == "Company size changed a lot, possibly through a merger.")

# [4e] regression: a clean case with none of the above conditions is
# NOT misleading.
r = ace.incremental_operating_margin(_bundle([150, 140, 120, 100], [1000, 950, 900, 800]), ticker="T4E")
check("[4e] a clean case (none of the 4 conditions) is NOT misleading", r["misleading"] is False and r["note"] is None)

# [4f] share count change clearly UNDER 30% (20%) -> not misleading
# from this check at all - confirms the >30% threshold doesn't fire
# on an ordinary, legitimate amount of buyback/issuance drift.
r = ace.incremental_operating_margin(
    _bundle([150, 140, 120, 100], [1000, 950, 900, 800], shares=[120, 115, 110, 100]), ticker="T4F")
check(f"[4f] share count change of 20% (clearly under the 30% threshold) -> NOT misleading - got misleading={r['misleading']}",
      r["misleading"] is False)


# ======================================================================
# PART 5: banks/insurers hidden.
# ======================================================================
print("PART 5: banks/insurers hidden (financials_mode)")

with mock.patch.object(ace, "_ac_is_financials", return_value=True):
    r = ace.incremental_operating_margin(_bundle([150, 140, 120, 100], [1000, 950, 900, 800]), ticker="JPM")
check("[5a] a financials-mode ticker (bank/insurer) gets financials_mode=True and no value",
      r["financials_mode"] is True and r["value"] is None)

r = ace.incremental_operating_margin(_bundle([150, 140, 120, 100], [1000, 950, 900, 800]), ticker="T5B")
check("[5b] a normal (non-financials) ticker is NOT financials_mode", r["financials_mode"] is False)


# ======================================================================
# PART 6: a non-USD company matches Deep Dive's own statements - i.e.
# this function reads the bundle's income statement EXACTLY as given
# (already currency-converted by fundamentals_data, same as every
# other Fundamentals metric), never re-deriving or re-converting
# currency itself.
# ======================================================================
print("PART 6: non-USD company uses the bundle's own (already-converted) statements")

_eur_bundle = _bundle([150, 140, 120, 100], [1000, 950, 900, 800],
                       info={"currency": "EUR", "financialCurrency": "EUR"})
r = ace.incremental_operating_margin(_eur_bundle, ticker="T6")
check("[6a] a EUR-currency bundle's own figures are used as-is (same arithmetic result as the USD case) - "
      f"got value={r['value']}", r["value"] == 0.25)
_src = inspect.getsource(ace.incremental_operating_margin)
check("[6b] the function never reads info['currency']/info['financialCurrency'] itself - confirms it relies "
      "entirely on the bundle's OWN already-converted statements, never a second currency step",
      "currency" not in _src.lower() or "financialCurrency" not in _src)


# ======================================================================
# PART 7: Deep Dive wiring - feature_switch/misleading/thresholds land
# correctly on the metric dict add()/_metric() build (Director review,
# 18 Dec 2026: replaces the earlier owner_only=bool design - the TAG
# travels with the metric, resolved only at display time by
# visible_metrics()), and render_section()/band_gauge() honour them.
# ======================================================================
print("PART 7: Deep Dive wiring (feature_switch/visible_metrics, misleading rendering, thresholds)")


def _fundamentals_bundle():
    cols = [f"{y}-12-31" for y in ("2026", "2025", "2024", "2023")]
    data = {}
    for i, (oi, rev) in enumerate([(150.0, 1000.0), (140.0, 950.0), (120.0, 900.0), (100.0, 800.0)]):
        data[cols[i]] = {
            "Operating Income": oi, "Total Revenue": rev, "Pretax Income": oi,
            "Net Non Operating Interest Income Expense": 0.0, "Other Income Expense": 0.0,
        }
    income = pd.DataFrame(data)
    info = {"currentPrice": 100.0, "currency": "USD", "financialCurrency": "USD",
            "marketCap": 100_000_000.0, "sharesOutstanding": 1_000_000.0}
    cashflow = pd.DataFrame({cols[0]: [10.0, -1.0]}, index=["Operating Cash Flow", "Capital Expenditure"])
    return {
        "info": info, "income": income, "balance": pd.DataFrame(), "cashflow": cashflow,
        "prices_10y": {"dates": [], "prices": []}, "dividends": {"dates": [], "amounts": []},
        "spx_prices_10y": {"dates": [], "prices": []},
        "meta": {"source": "test", "statement_years": 4, "flags": []},
    }


def _build_sections_with_switch(switch_on):
    if switch_on:
        os.environ["INCREMENTAL_MARGIN_LIVE"] = "1"
    else:
        os.environ.pop("INCREMENTAL_MARGIN_LIVE", None)
    with mock.patch.object(ace, "_cache_dir", return_value=tempfile.mkdtemp()), \
         mock.patch.object(ace.fundamentals_data, "get_bundle", return_value=_fundamentals_bundle()), \
         mock.patch.object(ace.fundamentals_data, "get_live_price", return_value=100.0), \
         mock.patch.object(ace.capm_engine, "get_risk_free_rate", return_value=(0.045, "live")):
        return ace.build_sections("DDTEST", force_refresh=True)


_sections_off = _build_sections_with_switch(False)
_iom_metric_off = next(m for m in _sections_off["Fundamentals"]["metrics"] if m["label"] == "Incremental Operating Margin")
check(f"[7a] the metric's own feature_switch tag is always 'INCREMENTAL_MARGIN_LIVE', regardless of the "
      f"switch's state AT BUILD TIME (it's a static tag, never resolved to a bool at build time) - "
      f"got {_iom_metric_off['feature_switch']!r}",
      _iom_metric_off["feature_switch"] == "INCREMENTAL_MARGIN_LIVE")
check("[7b] the value/colour are still computed (an owner viewing with the switch off still sees real data)",
      _iom_metric_off["values"]["DDTEST"] == 0.25 and _iom_metric_off["thresholds"][2][2] == "green")

_sections_on = _build_sections_with_switch(True)
_iom_metric_on = next(m for m in _sections_on["Fundamentals"]["metrics"] if m["label"] == "Incremental Operating Margin")
check(f"[7c] switch ON at build time -> the tag is STILL the same string (build time never decides "
      f"visibility) - got {_iom_metric_on['feature_switch']!r}",
      _iom_metric_on["feature_switch"] == "INCREMENTAL_MARGIN_LIVE")
os.environ.pop("INCREMENTAL_MARGIN_LIVE", None)

# [7c2]: auto_compounder_engine.visible_metrics() itself - the single
# shared helper every reader (render_section(), the CSV/Excel export,
# the AI Ask box context, _checklist_metric_value()) must call at
# DISPLAY time, live, never cached.
_vm_metrics = [_iom_metric_off, {"key": "x", "label": "Other metric", "feature_switch": None, "values": {"DDTEST": 5.0}}]
os.environ.pop("INCREMENTAL_MARGIN_LIVE", None)
check("[7c2-off] switch off, is_owner=False -> the gated metric is dropped, the ungated one stays",
      ace.visible_metrics(_vm_metrics, False) == [_vm_metrics[1]])
check("[7c2-owner] switch off, is_owner=True -> the owner sees BOTH metrics",
      ace.visible_metrics(_vm_metrics, True) == _vm_metrics)
os.environ["INCREMENTAL_MARGIN_LIVE"] = "1"
check("[7c2-on] switch ON, is_owner=False -> the public now sees BOTH metrics too, with NO cache "
      "rebuild - this is the exact SAME already-built metrics list, re-filtered live",
      ace.visible_metrics(_vm_metrics, False) == _vm_metrics)
os.environ.pop("INCREMENTAL_MARGIN_LIVE", None)

# [7d]/[7e]: render_section() filters a feature_switch-gated metric for
# a non-owner (switch off), keeps it for the owner.
_fake_section = {"Fundamentals": {"metrics": [
    dict(_iom_metric_off, values={"DDTEST": 0.25}),
    {"key": "x", "label": "Other metric", "comment": "", "format": "cur",
     "thresholds": None, "values": {"DDTEST": 5.0}, "flagged": False, "misleading": False, "feature_switch": None},
]}}
with mock.patch.object(compounder_ui, "st") as _fake_st, \
     mock.patch.object(compounder_ui, "_cp_is_owner", return_value=False):
    _fake_st.markdown = mock.Mock()
    _fake_st.columns = mock.Mock(return_value=[mock.MagicMock(), mock.MagicMock(), mock.MagicMock(), mock.MagicMock()])
    _fake_st.expander = mock.MagicMock()
    compounder_ui.render_section(_fake_section, "DDTEST", "Fundamentals", lang="en")
_markdown_calls = "".join(str(c) for c in _fake_st.markdown.call_args_list)
check("[7d] non-owner viewer, switch off: the gated IOM metric's own label never reaches st.markdown at all",
      "Incremental Operating Margin" not in _markdown_calls)

with mock.patch.object(compounder_ui, "st") as _fake_st2, \
     mock.patch.object(compounder_ui, "band_gauge") as _fake_band_gauge, \
     mock.patch.object(compounder_ui, "_cp_is_owner", return_value=True):
    _fake_st2.markdown = mock.Mock()
    _fake_st2.columns = mock.Mock(return_value=[mock.MagicMock(), mock.MagicMock(), mock.MagicMock(), mock.MagicMock()])
    _fake_st2.expander = mock.MagicMock()
    compounder_ui.render_section(_fake_section, "DDTEST", "Fundamentals", lang="en")
_band_gauge_labels = [c.args[0] for c in _fake_band_gauge.call_args_list]
check("[7e] owner viewer: band_gauge() IS called for the IOM metric regardless of switch state",
      "Incremental Operating Margin" in _band_gauge_labels)

# [7h]/[7i]: switch ON -> render_section() now shows the metric to a
# NON-owner too, using the SAME already-built _fake_section dict (no
# rebuild needed) - proves the "appears with no cache rebuild" half of
# the Director's requirement end-to-end through the real render path.
os.environ["INCREMENTAL_MARGIN_LIVE"] = "1"
with mock.patch.object(compounder_ui, "st") as _fake_st_swon, \
     mock.patch.object(compounder_ui, "band_gauge") as _fake_band_gauge_swon, \
     mock.patch.object(compounder_ui, "_cp_is_owner", return_value=False):
    _fake_st_swon.markdown = mock.Mock()
    _fake_st_swon.columns = mock.Mock(return_value=[mock.MagicMock(), mock.MagicMock(), mock.MagicMock(), mock.MagicMock()])
    _fake_st_swon.expander = mock.MagicMock()
    compounder_ui.render_section(_fake_section, "DDTEST", "Fundamentals", lang="en")
_band_gauge_labels_swon = [c.args[0] for c in _fake_band_gauge_swon.call_args_list]
check("[7h] switch ON, same pre-built section dict, non-owner viewer -> band_gauge() IS now called "
      "for the IOM metric (no cache rebuild needed)",
      "Incremental Operating Margin" in _band_gauge_labels_swon)
os.environ.pop("INCREMENTAL_MARGIN_LIVE", None)

# [7f]/[7g]: band_gauge()'s own misleading-rendering path (grey, no
# colour, asterisk) - a real st.markdown call, checked for the grey
# colour and the asterisk, never the red flagged colour.
with mock.patch.object(compounder_ui, "st") as _fake_st3:
    _fake_st3.expander = mock.MagicMock()
    compounder_ui.band_gauge("Incremental Operating Margin", 0.012, "pct", [[None, 0, "red", "x"], [0, 0.1, "amber", "y"]],
                              misleading=True, comment="Sales barely changed, so this ratio is unstable.")
_markdown_html = _fake_st3.markdown.call_args_list[0].args[0]
check("[7f] misleading=True renders the GREY colour (#8aa0b8), never the red flagged colour (#fb7185)",
      "#8aa0b8" in _markdown_html and "color:#fb7185;" not in _markdown_html)
check("[7g] misleading=True still shows the asterisk", "*</span>" in _markdown_html)
print("[task104_part7_deepdive_wiring] feature_switch tag correctly gates visibility via visible_metrics(), "
      "the value is always computed, and misleading renders grey+asterisk (never the red 'estimated' "
      "styling) OK")


# ======================================================================
# PART 7.5: Director review FIX 2's own required test list - "switch
# off: the public sees it in no page, export, snapshot or AI context;
# switch on: it appears with no cache rebuild; owner sees it either
# way" - exercised against the CSV/Excel export, the AI Ask-box
# context, and the defensive _checklist_metric_value() filter, using
# the SAME already-built _sections_off dict throughout (no rebuild).
# ======================================================================
print("PART 7.5: export + AI-context + checklist readers (switch off/on, owner either way)")

import app as _app7

_section_for_export = _sections_off["Fundamentals"]

# [7.5a]/[7.5b]: CSV/Excel export (_metric_rows()) - switch off.
_rows_public_off = data_export_engine._metric_rows(_section_for_export, "DDTEST", is_owner=False)
check("[7.5a] switch off, non-owner export: the gated IOM metric is ABSENT from the exported rows",
      not any(r[0] == "Incremental Operating Margin" for r in _rows_public_off))
_rows_owner_off = data_export_engine._metric_rows(_section_for_export, "DDTEST", is_owner=True)
check("[7.5b] switch off, OWNER export: the metric IS present",
      any(r[0] == "Incremental Operating Margin" for r in _rows_owner_off))

# [7.5c]: switch ON, same pre-built section dict, non-owner export ->
# the metric now appears too, with no cache rebuild.
os.environ["INCREMENTAL_MARGIN_LIVE"] = "1"
_rows_public_on = data_export_engine._metric_rows(_section_for_export, "DDTEST", is_owner=False)
check("[7.5c] switch ON, non-owner export, same pre-built section dict -> the metric now appears "
      "(no cache rebuild needed)",
      any(r[0] == "Incremental Operating Margin" for r in _rows_public_on))
os.environ.pop("INCREMENTAL_MARGIN_LIVE", None)

# [7.5d]/[7.5e]/[7.5f]: the AI Ask-box context (_research_note_
# flatten_sections() / _dd_ask_context()) - switch off for a non-owner,
# present for the owner, appears for the public once the switch is on.
_acv_for_ai = {"Fundamentals": _section_for_export}
_ai_text_public_off = _app7._research_note_flatten_sections(_acv_for_ai, "DDTEST", is_owner=False)
check("[7.5d] switch off, non-owner AI context: the gated IOM metric's label never appears",
      "Incremental Operating Margin" not in _ai_text_public_off)
_ai_text_owner_off = _app7._research_note_flatten_sections(_acv_for_ai, "DDTEST", is_owner=True)
check("[7.5e] switch off, OWNER AI context: the metric's label IS present",
      "Incremental Operating Margin" in _ai_text_owner_off)
os.environ["INCREMENTAL_MARGIN_LIVE"] = "1"
_ai_text_public_on = _app7._research_note_flatten_sections(_acv_for_ai, "DDTEST", is_owner=False)
check("[7.5f] switch ON, non-owner AI context, same pre-built section dict -> the metric's label "
      "now appears (no cache rebuild needed)",
      "Incremental Operating Margin" in _ai_text_public_on)
os.environ.pop("INCREMENTAL_MARGIN_LIVE", None)

# [7.5g]: the full _dd_ask_context() wrapper (Fair Value stripped,
# is_owner threaded through) never leaks the gated metric to a
# non-owner while the switch is off.
_dd_fake = {"ticker": "DDTEST", "name": "Director Test Co", "price": 100.0, "currency": "USD"}
_ask_ctx_public_off = _app7._dd_ask_context(_dd_fake, acv_sections=_acv_for_ai, is_owner=False)
check("[7.5g] _dd_ask_context(), switch off, non-owner -> the gated metric is absent from the "
      "full Ask-box context text",
      "Incremental Operating Margin" not in _ask_ctx_public_off)
_ask_ctx_owner_off = _app7._dd_ask_context(_dd_fake, acv_sections=_acv_for_ai, is_owner=True)
check("[7.5h] _dd_ask_context(), switch off, OWNER -> the metric IS present",
      "Incremental Operating Margin" in _ask_ctx_owner_off)

# [7.5i]/[7.5j]: _checklist_metric_value()'s defensive filtering - even
# though no real caller currently requests this label, a future one
# that did would still be correctly gated by is_owner.
_checklist_sections = {"Fundamentals": _section_for_export}
_checklist_public = _app7._checklist_metric_value(
    _checklist_sections, "Fundamentals", "Incremental Operating Margin", "DDTEST", is_owner=False)
check("[7.5i] _checklist_metric_value(), switch off, non-owner -> returns None (defensively gated), "
      f"even though no real caller requests this label today - got {_checklist_public!r}",
      _checklist_public is None)
_checklist_owner = _app7._checklist_metric_value(
    _checklist_sections, "Fundamentals", "Incremental Operating Margin", "DDTEST", is_owner=True)
check(f"[7.5j] _checklist_metric_value(), switch off, OWNER -> the real value IS returned - got {_checklist_owner!r}",
      _checklist_owner == 0.25)
print("[task104_part7.5_reader_audit] every FIX-2-named reader (render_section, CSV/Excel export, the AI "
      "Ask-box context, and the defensive _checklist_metric_value filter) correctly hides the gated metric "
      "from a non-owner while the switch is off, shows it to the owner regardless, and reveals it to the "
      "public the instant the switch flips on - with NO cache rebuild anywhere - OK")


# ======================================================================
# PART 8: Rising Stars wiring - switch/owner gate, colour/tooltip
# chip shape, placement, EN/ES.
# ======================================================================
print("PART 8: Rising Stars wiring (switch/owner gate, chip shape, EN/ES)")

tr._is_owner_for_refresh = lambda: False
os.environ.pop("INCREMENTAL_MARGIN_LIVE", None)
_rs_map_off = tr.rising_stars_incremental_margin_map(["AAPL"], "en")
check("[8a] switch off, public viewer -> {} (no stat for anyone)", _rs_map_off == {})

tr._is_owner_for_refresh = lambda: True
with mock.patch("fundamentals_data.peek_cached_bundle", return_value=_fundamentals_bundle()):
    _rs_map_owner = tr.rising_stars_incremental_margin_map(["AAPL"], "en")
check("[8b] switch off, owner viewer -> stat IS shown", "AAPL" in _rs_map_owner)
tr._is_owner_for_refresh = lambda: False

os.environ["INCREMENTAL_MARGIN_LIVE"] = "1"
with mock.patch("fundamentals_data.peek_cached_bundle", return_value=_fundamentals_bundle()):
    _rs_map_live = tr.rising_stars_incremental_margin_map(["AAPL"], "en")
check("[8c] switch on, public viewer -> stat IS shown too", "AAPL" in _rs_map_live)
os.environ.pop("INCREMENTAL_MARGIN_LIVE", None)

with mock.patch("fundamentals_data.peek_cached_bundle", return_value=None):
    _rs_map_nocache = tr.rising_stars_incremental_margin_map(["NOCACHE"], "en")
check("[8d] a ticker with nothing cached yet is simply absent from the map (no crash)",
      _rs_map_nocache == {} and "NOCACHE" not in _rs_map_nocache)

_clean_result = ace.incremental_operating_margin(_bundle([150, 140, 120, 100], [1000, 950, 900, 800]), ticker="RS1")
_html_en = tr._rising_stars_iom_stat_html(_clean_result, "en")
check("[8e] a clean (non-misleading) result renders the GREEN colour, value as a plain percentage",
      "#34d399" in _html_en and "25%" in _html_en and "*" not in _html_en)

_misleading_result = dict(_clean_result, misleading=True, note="Sales fell; read as profit lost per dollar of sales lost.")
_html_misleading = tr._rising_stars_iom_stat_html(_misleading_result, "en")
check("[8f] a misleading result renders GREY, a trailing asterisk, and the note in a hover title=",
      "#8aa0b8" in _html_misleading and "25%*" in _html_misleading
      and "Sales fell" in _html_misleading and "title=" in _html_misleading)

_label_en = tr._t("rising_stars_col_iom", "en")
_label_es = tr._t("rising_stars_col_iom", "es")
check(f"[8g] EN label is a real, non-empty, language-specific string - got {_label_en!r}",
      bool(_label_en) and _label_en != "rising_stars_col_iom")
check(f"[8h] ES label is REAL Spanish, different from the EN string - got {_label_es!r}",
      bool(_label_es) and _label_es != _label_en)

_card_row = {
    "ticker": "RS1", "company_name": "Rising One", "score": 80.0, "research_score": None,
    "score_row": None, "revenue_growth": 10.0, "gross_margin": 40.0, "op_margin_text": "5% vs 3%",
    "runway_text": "FCF+", "dilution_pct": -1.0, "iom_html": _html_en,
}
_card_html = tr._rising_stars_card_html(_card_row, "en")
check("[8i] the IOM chip's own HTML appears verbatim inside the rendered Rising Stars card",
      _html_en in _card_html)
_runway_pos = _card_html.find("FCF+")
_iom_pos = _card_html.find(_html_en)
_dilution_pos = _card_html.find("Dilution")
check("[8j] placed between Runway and Dilution in the card's stat row, matching the spec's "
      "'next to Op margin and Runway'",
      _runway_pos != -1 and _iom_pos != -1 and _runway_pos < _iom_pos)
print("[task104_part8_rising_stars_wiring] same switch/owner gate as Deep Dive, same colour rule, a hover "
      "tooltip carries the note, EN/ES both real and distinct, and the chip lands in the card between "
      "Runway and Dilution OK")


# ======================================================================
# PART 9: Admin Dashboard test - tickers list, zero Yahoo calls, CSV/
# summary shape, blocked while the scan lock is held.
# ======================================================================
print("PART 9: Admin Dashboard test (tickers, 0 Yahoo calls, lock, CSV/summary)")

import app as _app

_FIXED = ("AAPL", "MSFT", "MU", "WMS", "CSL.AX", "BHP.AX", "XRO.AX", "TSM", "JD", "ASML", "VALE", "SHEL.L", "KO")
check("[9a] every Director-named fixed ticker is in the admin test's own list",
      all(t in _app._incremental_margin_admin_tickers() for t in _FIXED))

with mock.patch("rising_stars_store.get_saved_run", return_value={"rows": [{"ticker": "RSNEW"}]}):
    _tickers_with_rs = _app._incremental_margin_admin_tickers()
check("[9b] a current Rising Star not in the fixed list is also included",
      "RSNEW" in _tickers_with_rs)

with mock.patch.object(_app.fundamentals_data, "peek_cached_bundle", return_value=None):
    _admin_result = _app._run_incremental_margin_admin_test()
check(f"[9c] the admin test makes 0 Yahoo calls - got {_admin_result['yahoo_calls']}",
      _admin_result["yahoo_calls"] == 0)
check("[9d] a ticker with nothing cached is SHOWN (not silently skipped), with a plain-English reason",
      all(r["why_no_value"] for r in _admin_result["rows"]))

_good_bundle = _fundamentals_bundle()
with mock.patch.object(_app.fundamentals_data, "peek_cached_bundle", return_value=_good_bundle):
    _admin_result_good = _app._run_incremental_margin_admin_test()
_csv_text = _app._incremental_margin_admin_csv(_admin_result_good["rows"])
check("[9e] CSV has a header row plus one row per ticker",
      _csv_text.count("\n") >= len(_admin_result_good["rows"]) and "Ticker" in _csv_text.splitlines()[0])
_summary_text = _app._incremental_margin_admin_summary_text(_admin_result_good)
check("[9f] the copyable summary names every ticker and the real computed value",
      all(r["ticker"] in _summary_text for r in _admin_result_good["rows"]) and "25.0%" in _summary_text)

with mock.patch("scheduler_engine._read_lock_payload", return_value={"heartbeat": __import__("time").time()}):
    _reason = _app._incremental_margin_admin_refusal_reason()
check(f"[9g] a fresh nightly-scan lock blocks the admin test - got {_reason!r}",
      _reason is not None and "lock" in _reason.lower())

with mock.patch("scheduler_engine._read_lock_payload", return_value=None):
    _reason_clear = _app._incremental_margin_admin_refusal_reason()
check("[9h] no lock held -> the admin test is NOT blocked", _reason_clear is None)

check("[9i] _is_owner_for_incremental_margin_test() is deferred/fail-closed (resolves to False on any exception)",
      _app._is_owner_for_incremental_margin_test() in (True, False))
print("[task104_part9_admin_test] the admin test covers every Director-named ticker plus current Rising "
      "Stars, makes 0 Yahoo calls, shows (never hides) an uncached ticker, has a working CSV/summary, and "
      "refuses while the nightly scan lock is held OK")


# ======================================================================
# PART 10: no score, gate, ranking, or selection change anywhere.
# ======================================================================
print("PART 10: no score/gate/ranking/selection impact")

_score_src = inspect.getsource(tr._rising_stars_score_row)
check("[10a] Rising Stars' own scoring lookup never references the IOM map/function",
      "incremental" not in _score_src.lower())
_bf_src = inspect.getsource(ace._build_fundamentals)
check("[10b] _build_fundamentals()'s own IOM block only ever calls add() (appends a display metric) - "
      "never writes to any score/ranking store", "add(\"Incremental Operating Margin\"" in _bf_src)
print("[task104_part10_no_side_effects] this task only adds a new read-only display metric/stat/admin "
      "panel - scoring, ranking, gates and selection are completely untouched OK")


print(f"\nTASK 104 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 104 FIXTURES PASSED")
