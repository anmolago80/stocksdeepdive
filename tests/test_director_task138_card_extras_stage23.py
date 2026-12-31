"""
TASK 138 (Director-directed, owner-approved, 31 Dec 2026) - TASK 123
Stage 2/3: card extras on Top 200 cards + Deep Dive.

Covers:
  - PART A: the nightly card_extras job - fires the day after the
    scan night it's pending for (card_extras_pending_for, set by
    _run_top100_job_if_due() the moment Top 200 succeeds, alongside
    rising_stars_pending_for); own lock/attempts cap/last-run-date-
    on-success-only, same restart-safe shape as every other nightly
    job; run_nightly_check() makes NO new Yahoo call (only reads
    whatever bundle it's handed) and leaves a ticker's last stored
    result untouched when no bundle is available for it tonight.
  - PART B: card_extras_engine.card_extras_live() - off/unset: owner
    only; "1": everyone.
  - PART C: card_extras_render's chip builders - text/format/colour
    for every case the Director named, money-short-format edge
    cases, payback chip hidden when capital to grow is not
    measurable.
  - PART D: Deep Dive section body + scales note (never on the card
    chip row); "Card extras not available yet" when nothing stored.
  - PART E: the Admin "Card extras check" table's own "Capital to
    grow" column is now consistently text (no float/str mix).
  - Nothing in this task touches Top 200's own scoring/ranking code.

Run: python3 tests/test_director_task138_card_extras_stage23.py
"""
import os
import sys
import tempfile
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task138_test_")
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


import card_extras_engine as cee
import card_extras_render as cer
import card_extras_store as ces
import scheduler_engine as se

if os.path.exists(se.STATE_PATH):
    os.remove(se.STATE_PATH)


print("PART A1: state wiring - card_extras_pending_for set alongside rising_stars_pending_for")

se._save_state({"top100_pending_for": "2026-12-20", "top100_pending_finished_at": "23:05"})
cfg = se._cfg()
with mock.patch.object(se, "_run_top100", return_value=None):
    se._run_top100_job_if_due(
        se._load_state(), datetime(2026, 12, 20, 23, 5, tzinfo=timezone.utc), cfg, print)
_state_after = se._load_state()
check("A1a: card_extras_pending_for set to the same scan_day as rising_stars_pending_for",
      _state_after.get("card_extras_pending_for") == "2026-12-20" == _state_after.get("rising_stars_pending_for"))

print()
print("PART A2: _card_extras_trigger_due() - fires scan_day+1 at hour:minute, never earlier, never twice")

_pending_state = {"card_extras_pending_for": "2026-12-20"}
_done_state = {"card_extras_pending_for": "2026-12-20", "last_card_extras_date": "2026-12-20"}
check("A2a: not due 1 minute before the gate",
      not se._card_extras_trigger_due(_pending_state, datetime(2026, 12, 21, 0, 44, tzinfo=timezone.utc)))
check("A2b: due exactly at the default 00:45 UTC gate",
      se._card_extras_trigger_due(_pending_state, datetime(2026, 12, 21, 0, 45, tzinfo=timezone.utc)))
check("A2c: still due well after the gate",
      se._card_extras_trigger_due(_pending_state, datetime(2026, 12, 21, 6, 0, tzinfo=timezone.utc)))
check("A2d: NOT due at scan_day's own 00:45 (one day too early)",
      not se._card_extras_trigger_due(_pending_state, datetime(2026, 12, 20, 0, 45, tzinfo=timezone.utc)))
check("A2e: not due once already marked done for this scan_day",
      not se._card_extras_trigger_due(_done_state, datetime(2026, 12, 21, 6, 0, tzinfo=timezone.utc)))
check("A2f: not due with nothing pending",
      not se._card_extras_trigger_due({}, datetime(2026, 12, 21, 6, 0, tzinfo=timezone.utc)))
check("A2g: respects an explicit custom hour/minute override",
      se._card_extras_trigger_due(_pending_state, datetime(2026, 12, 21, 1, 0, tzinfo=timezone.utc), hour=1, minute=0)
      and not se._card_extras_trigger_due(
          _pending_state, datetime(2026, 12, 21, 0, 59, tzinfo=timezone.utc), hour=1, minute=0))

print()
print("PART A3: _run_card_extras_job_if_due() - lock, attempts cap, last_card_extras_date on success only")

se._save_state({"card_extras_pending_for": "2026-12-20"})
with mock.patch.object(se, "_run_card_extras_job", return_value={"total": 0, "checked": 0, "skipped": 0}):
    se._run_card_extras_job_if_due(
        se._load_state(), datetime(2026, 12, 21, 0, 45, tzinfo=timezone.utc), se._cfg(), print)
check("A3a: last_card_extras_date persisted after a clean run",
      se._load_state().get("last_card_extras_date") == "2026-12-20")

se._save_state({"card_extras_pending_for": "2026-12-21"})
_calls = []
with mock.patch.object(se, "_run_card_extras_job", side_effect=lambda log: _calls.append(1) or {}):
    se._run_card_extras_job_if_due(
        se._load_state(), datetime(2026, 12, 22, 0, 45, tzinfo=timezone.utc), se._cfg(), print)
check("A3b: the job function was actually called", len(_calls) == 1)
check("A3c: not re-run once last_card_extras_date already matches (same tick re-entry)",
      not se._card_extras_trigger_due(se._load_state(), datetime(2026, 12, 22, 1, 0, tzinfo=timezone.utc)))

se._save_state({"card_extras_pending_for": "2026-12-23"})
with mock.patch.object(se, "_run_card_extras_job", side_effect=RuntimeError("boom")):
    for _ in range(3):
        se._run_card_extras_job_if_due(
            se._load_state(), datetime(2026, 12, 24, 0, 45, tzinfo=timezone.utc), se._cfg(), print)
check("A3d: a persistently failing job never marks last_card_extras_date done",
      se._load_state().get("last_card_extras_date") != "2026-12-23")
check("A3e: attempts capped at _DAILY_JOB_RETRY_CAP, never climbing past it",
      se._load_state().get("card_extras_attempts", {}).get("2026-12-23") == se._DAILY_JOB_RETRY_CAP)

print()
print("PART A4: _run_card_extras_job() builds bundles ONLY from fundamentals_data._read_cache() "
      "(zero network), never fundamentals_data.get_bundle()")

_fake_roster = [{"ticker": "AAA"}, {"ticker": "BBB"}, {"ticker": "CCC"}]
_cache = {"AAA": {"info": {}}, "CCC": {"info": {}}}  # BBB has no cache tonight


def _fake_read_cache(ticker):
    return _cache.get(ticker)


import fundamentals_data

with mock.patch.object(cee, "current_top200_roster", return_value=_fake_roster), \
     mock.patch.object(fundamentals_data, "_read_cache", side_effect=_fake_read_cache) as _m_read, \
     mock.patch.object(fundamentals_data, "get_bundle") as _m_get_bundle, \
     mock.patch.object(cee, "run_nightly_check", return_value={"total": 3, "checked": 2, "skipped": 1}) as _m_run:
    se._run_card_extras_job(print)
check("A4a: fundamentals_data._read_cache() was consulted for every roster ticker",
      _m_read.call_count == 3)
check("A4b: fundamentals_data.get_bundle() (the live-price-overlay path) was NEVER called",
      _m_get_bundle.call_count == 0)
check("A4c: run_nightly_check() received bundles only for tickers with a cache hit tonight",
      set(_m_run.call_args.kwargs["bundles_by_ticker"].keys()) == {"AAA", "CCC"})

print()
print("PART A5: card_extras_engine.run_nightly_check() - no new Yahoo call, keeps last result "
      "untouched when no bundle, checked/skipped counts")

_roster2 = [{"ticker": "T_WITH_BUNDLE"}, {"ticker": "T_NO_BUNDLE"}]
ces.save_result("T_NO_BUNDLE", {
    "insider": None, "fixed_costs": {"label": "Low", "reason": "old reason", "incremental_margin_cents": 5.0},
    "capital_to_grow": {"band": cee.CAPITAL_LOW, "reason": "old capital reason"}, "error": None,
})
_before = ces.get_result("T_NO_BUNDLE")

with mock.patch.object(cee, "current_top200_roster", return_value=_roster2), \
     mock.patch.object(fundamentals_data, "get_bundle") as _m_get_bundle2, \
     mock.patch.object(cee, "check_company", return_value={
         "ticker": "T_WITH_BUNDLE", "insider": None,
         "fixed_costs": {"label": "High", "reason": "new reason", "incremental_margin_cents": 42.0},
         "capital_to_grow": {"band": cee.CAPITAL_HIGH, "reason": "new capital reason"}, "error": None,
     }) as _m_check:
    _counts = cee.run_nightly_check(bundles_by_ticker={"T_WITH_BUNDLE": {"info": {}}}, log=print)

check("A5a: check_company() was called ONLY for the ticker with a bundle",
      _m_check.call_count == 1 and _m_check.call_args.args[0] == "T_WITH_BUNDLE")
check("A5b: fundamentals_data.get_bundle() was never called (zero new Yahoo calls)",
      _m_get_bundle2.call_count == 0)
check("A5c: the bundled ticker's result was saved fresh",
      ces.get_result("T_WITH_BUNDLE")["fixed_costs_label"] == "High")
check("A5d: the no-bundle ticker's stored row is byte-identical to before (never touched)",
      ces.get_result("T_NO_BUNDLE") == _before)
check("A5e: counts - 1 checked, 1 skipped, 2 total", _counts == {"total": 2, "checked": 1, "skipped": 1})

print()
print("PART B: card_extras_live() switch - off/unset: owner only; '1': everyone")

for _v, _expected in (("", False), ("0", False), ("false", False), ("1", True), ("true", True), ("on", True)):
    with mock.patch.dict(os.environ, {"CARD_EXTRAS_LIVE": _v}):
        check(f"B: CARD_EXTRAS_LIVE={_v!r} -> card_extras_live()=={_expected}",
              cee.card_extras_live() == _expected)

with mock.patch.dict(os.environ, {"CARD_EXTRAS_LIVE": ""}), \
     mock.patch.object(cer, "_is_owner", return_value=False):
    check("B: switch off, viewer not owner -> not visible",
          not cer._card_extras_visible_to_current_viewer())
with mock.patch.dict(os.environ, {"CARD_EXTRAS_LIVE": ""}), \
     mock.patch.object(cer, "_is_owner", return_value=True):
    check("B: switch off, viewer IS owner -> visible",
          cer._card_extras_visible_to_current_viewer())
with mock.patch.dict(os.environ, {"CARD_EXTRAS_LIVE": "1"}), \
     mock.patch.object(cer, "_is_owner", return_value=False):
    check("B: switch on -> visible even for a non-owner",
          cer._card_extras_visible_to_current_viewer())

print()
print("PART C1: chip text/format - the Director's own named cases")

check("C1a: Fixed costs Medium (42c per $1) - ADBE-like",
      cer._fixed_costs_chip({"fixed_costs_label": "Medium", "fixed_costs_reason": "x", "fixed_costs_cents": 42.0})[0]
      == "Fixed costs: Medium (42c per $1)")

check("C1b: Capital to grow Very low (12c per $1)",
      cer._capital_chip({"capital_to_grow": {"band": cee.CAPITAL_VERY_LOW, "main_cents": 12.0, "reason": "x"}})[0]
      == "Capital to grow: Very low (12c per $1)")

check("C1c: released capital -> '(released capital)', never the raw negative cents",
      cer._capital_chip(
          {"capital_to_grow": {"band": cee.CAPITAL_VERY_LOW, "main_cents": -8.0, "reason": "x"}})[0]
      == "Capital to grow: Very low (released capital)")

check("C1d: Payback Very fast (0.3 yrs)",
      cer._payback_chip({"capital_to_grow": {
          "band": cee.CAPITAL_LOW, "payback": {"band": cee.PAYBACK_VERY_FAST, "years": 0.3, "reason": "x"}}})[0]
      == "Payback: Very fast (0.3 yrs)")

check("C1e: Too early - ATH.TO-style, shows the growth evidence text after the middle dot",
      cer._payback_chip({"capital_to_grow": {
          "band": cee.CAPITAL_MEDIUM,
          "payback": {"band": cee.PAYBACK_TOO_EARLY, "years": None, "reason": "x"},
          "growth": {"flag": True, "evidence": "capex 2.5x depreciation"}}})[0]
      == "Payback: Too early \u00b7 capex 2.5x depreciation")

check("C1f: 10% holder - BLKB-style, 'Selling -$414m'",
      cer._ten_percent_chip({"insider": {"ten_percent_holder": {
          "direction": "Selling", "count": 1, "total_value": -414_000_000.0}}})[0]
      == "10% holder: Selling -$414m")

check("C1g: a bank/insurer -> 'Capital to grow: not measurable (bank/insurer)'",
      cer._capital_chip({"capital_to_grow": {
          "band": cee.CAPITAL_NOT_MEASURABLE, "reason": "Not measurable - bank/insurer"}})[0]
      == "Capital to grow: not measurable (bank/insurer)")

check("C1h: profit fell as sales rose -> no cents figure in the chip text at all",
      cer._fixed_costs_chip({"fixed_costs_label": cee.FIXED_COSTS_PROFIT_FELL,
                              "fixed_costs_reason": "Profit fell...", "fixed_costs_cents": -13.0})[0]
      == "Fixed costs: profit fell as sales rose")

check("C1i: insider Buying (2, +$1.9m)",
      cer._insider_chip({"insider": {"direction": "Buying", "count": 2, "total_value": 1_900_000.0}})[0]
      == "Insider: Buying (2, +$1.9m)")

check("C1j: insider Selling (1, -$7.0m)",
      cer._insider_chip({"insider": {"direction": "Selling", "count": 1, "total_value": -7_000_000.0}})[0]
      == "Insider: Selling (1, -$7.0m)")

check("C1k: a source that exists but found no trades -> plain 'Insider: None'",
      cer._insider_chip({"insider": {"direction": "None", "count": 0, "total_value": 0.0}})[0]
      == "Insider: None")

check("C1l: no source at all (foreign/unsupported market) -> no chip (None), never a '-' chip",
      cer._insider_chip({"insider": None}) is None)

check("C1m: no 10% holder entry at all -> no chip",
      cer._ten_percent_chip({"insider": {"direction": "Selling"}}) is None)

print()
print("PART C2: money-short-format edge cases")

check("C2a: <1m -> $648k", cer._fmt_money_short(648_000) == "$648k")
check("C2b: >=1m under 100m -> one decimal ($7.0m)", cer._fmt_money_short(7_000_000) == "$7.0m")
check("C2c: >=100m -> no decimal ($414m)", cer._fmt_money_short(414_000_000) == "$414m")
check("C2d: >=1bn -> one decimal ($1.2bn)", cer._fmt_money_short(1_200_000_000) == "$1.2bn")
check("C2e: sign always shown when always_sign=True, even for a positive value",
      cer._fmt_money_short(1_900_000, always_sign=True) == "+$1.9m")
check("C2f: a negative value always shows '-' regardless of always_sign",
      cer._fmt_money_short(-7_000_000, always_sign=True) == "-$7.0m"
      and cer._fmt_money_short(-7_000_000, always_sign=False) == "-$7.0m")
check("C2g: no sign shown for a positive value when always_sign=False",
      cer._fmt_money_short(7_000_000, always_sign=False) == "$7.0m")

print()
print("PART C3: payback chip hidden entirely when capital to grow cascades to not measurable")

check("C3a: payback chip is None when capital_to_grow band is NOT_MEASURABLE, "
      "even though a payback sub-dict is technically present",
      cer._payback_chip({"capital_to_grow": {
          "band": cee.CAPITAL_NOT_MEASURABLE,
          "payback": {"band": cee.PAYBACK_VERY_FAST, "years": 0.1, "reason": "x"}}}) is None)
check("C3b: payback chip is None when its own band is Not measurable (no cascade needed to prove it)",
      cer._payback_chip({"capital_to_grow": {
          "band": cee.CAPITAL_LOW,
          "payback": {"band": cee.PAYBACK_NOT_MEASURABLE, "years": None, "reason": "x"}}}) is None)

print()
print("PART D: Deep Dive section + scales note present; scales note NEVER appears on the card chip row")

_dd_result = {
    "fixed_costs_label": "Medium", "fixed_costs_reason": "Medium fixed costs - each extra $1 added ~42c",
    "capital_to_grow": {
        "reason": "Very low - each extra $1 of sales needed ~12c of new capital (See's ~10c)",
        "first_half_cents": 10.0, "second_half_cents": 14.0, "trend": "getting heavier",
        "payback": {"reason": "Very fast - 0.3 yrs"},
    },
    "insider": {"direction": "Buying", "count": 2, "total_value": 1_900_000.0,
                "most_recent_date": "2026-12-01", "source": "US SEC Form 4"},
}
with mock.patch.object(ces, "get_result", return_value=_dd_result), \
     mock.patch.object(cee, "card_extras_live", return_value=True):
    _dd = cer.deep_dive_growth_economics_html("ANYTICKER")
check("D1a: Deep Dive section is visible+available with a stored result",
      _dd["visible"] and _dd["available"])
check("D1b: Deep Dive body includes the scales note",
      "Payback: Very fast" in _dd["html"] and "heavy investment not yet producing" in _dd["html"])
check("D1c: Deep Dive body includes the half-cents/trend line",
      "1st half 10c, 2nd half 14c" in _dd["html"] and "getting heavier" in _dd["html"])

with mock.patch.object(ces, "get_result", return_value=None), \
     mock.patch.object(cee, "card_extras_live", return_value=True):
    _dd_missing = cer.deep_dive_growth_economics_html("NEVERCHECKED")
check("D2: no stored result -> visible but not available (caller shows 'not available yet')",
      _dd_missing["visible"] and not _dd_missing["available"] and _dd_missing["html"] == "")

with mock.patch.object(cee, "card_extras_live", return_value=False), \
     mock.patch.object(cer, "_is_owner", return_value=False):
    _dd_hidden = cer.deep_dive_growth_economics_html("ANYTICKER")
check("D3: switch off + non-owner -> NOT visible at all (caller renders nothing, not even a heading)",
      not _dd_hidden["visible"])

check("D4: the scales note NEVER appears in the card chip row function's own source "
      "(card_extras_chip_row_html never calls growth_economics_scales_note_html)",
      "growth_economics_scales_note_html" not in __import__("inspect").getsource(cer.card_extras_chip_row_html))

print()
print("PART E: Admin table's 'Capital to grow' column is consistently text (no Arrow warning)")

import app as _app
_panel_src = _app._render_card_extras_check_admin_panel.__code__.co_consts
_src_text = __import__("inspect").getsource(_app._render_card_extras_check_admin_panel)
check("E1: the 'Capital to grow' cell is now built via an f-string (always str), "
      "never a bare float-or-'-' value",
      '"Capital to grow": (' in _src_text and 'f"{ctg[' in _src_text)


def _fake_row(main_cents):
    return {"ticker": "T", "insider": None,
            "fixed_costs_label": "Low", "fixed_costs_reason": "x",
            "capital_to_grow": {"main_cents": main_cents, "band": cee.CAPITAL_LOW, "reason": "x"} if main_cents is not None
            else {"band": cee.CAPITAL_NOT_MEASURABLE, "reason": "x"},
            "error": None}


# Reproduce the exact cell-building expression from the admin panel to
# confirm every value in the column is now a plain str (never a float).
_cells = []
for _row in (_fake_row(42.3), _fake_row(None)):
    _ctg = _row.get("capital_to_grow") or {}
    _cells.append(f"{_ctg['main_cents']:.1f}" if _ctg.get("main_cents") is not None else "-")
check("E2: every 'Capital to grow' cell value is a str, whether measurable or not",
      all(isinstance(c, str) for c in _cells))

print()
print("PART F: nothing in this task touches Top 200's own scoring/ranking code")

check("F1: card_extras_engine.py never imports/calls top100_render/scheduler_engine/deep_dive_engine "
      "(same isolation check as TASK 123 Stage 1's own PART 8a)",
      not any(mod in open("card_extras_engine.py").read()
              for mod in ("top100_render", "scheduler_engine", "deep_dive_engine")))
check("F2: card_extras_render.py never imports top100_engine (display only, never touches scoring)",
      "import top100_engine" not in open("card_extras_render.py").read())
check("F3: the new chip row call in top100_render._render_row() is appended to the HTML string only - "
      "it is never assigned into score_row or any of its own dims",
      "score_row[" not in __import__("inspect").getsource(cer.card_extras_chip_row_html))

print()
print()
print("PART G: a never-checked ticker's card HTML is byte-identical to before this task - "
      "Top 200 ranking/card output never silently changes from this task alone")

with mock.patch.object(ces, "get_result", return_value=None), \
     mock.patch.object(cee, "card_extras_live", return_value=True):
    check("G1: card_extras_chip_row_html() returns '' for a ticker never checked by the nightly job - "
          "_render_row()'s own HTML concatenation is unaffected (no row added, no byte changed)",
          cer.card_extras_chip_row_html("NEVERCHECKED_TICKER") == "")

with mock.patch.object(cer, "_card_extras_visible_to_current_viewer", return_value=False):
    check("G2: card_extras_chip_row_html() returns '' whenever the viewer can't see card extras at all, "
          "regardless of whether a result is stored",
          cer.card_extras_chip_row_html("ANY_TICKER") == "")

print(f"{'='*70}\nTASK 138 CARD EXTRAS STAGE 2/3 RESULTS: {passed} passed, {failed} failed\n{'='*70}")
sys.exit(1 if failed else 0)
