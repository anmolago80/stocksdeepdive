"""
TASK 89 (Director-directed, Director-verified, 2 Dec 2026) - "What
changed" strip: give NEW chips the same score/cut-off hover as
DROPPED.

Director-verified bug: top100_engine.pool_changes() returned "new" as
a bare list of ticker strings, and top100_render._changes_strip()
rendered them with no tooltip at all - while dropped chips have
carried a score/cut-off reason since TASK 83. Every current_pool() row
already stores both "value_score" and "cutoff_value_score".

Fix:
  1. pool_changes()'s "new" is now a list of {"ticker", "value_score",
     "cutoff"} dicts read straight off that ticker's own row in
     `current` (cutoff = that row's own "cutoff_value_score"). Missing
     either value on that row -> {"ticker", "value_score": None,
     "cutoff": None}, never fabricated.
  2. _changes_strip()'s new chips get a tooltip via the new
     top100_render._new_chip_reason_text(): "Value Score <v> - above
     tonight's cut-off of <c> (<+gap>)" with real values, or "Entered
     the Top 200 tonight" (no numbers) when either value is missing.
     Same 1-decimal number formatting _dropped_reason_text() already
     uses for its own "below_cutoff" text.
  3. The only other real caller of pool_changes()["new"] in this repo
     (top100_render._changes_strip() itself - confirmed by grep; no
     email/digest code reads it) is updated to the new dict shape.

No change to selection, scoring, rubric, cache keys, or any API call.

Run: python3 tests/test_director_task89_new_chip_tooltip.py
"""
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


import ai_auth_state
import i18n
import scan_store
import top100_engine as te
import top100_render as tr


def _mk_row(ticker, score_row=None, score_failure=None, presence_nights=1,
            value_score=50.0, mos_pct=None):
    return {"ticker": ticker, "score_row": score_row, "score_failure": score_failure,
            "presence_nights": presence_nights, "value_score": value_score, "mos_pct": mos_pct}


# ======================================================================
# PART 1 (item 1): pool_changes()'s "new" is now {"ticker",
# "value_score", "cutoff"} dicts, read off the current-pool row.
# ======================================================================
_current = [
    {"ticker": "NEWCO", "value_score": 55.3, "cutoff_value_score": 49.2},
    {"ticker": "NONUMS", "value_score": None, "cutoff_value_score": None},
    {"ticker": "PARTIAL", "value_score": 60.0},  # no cutoff_value_score key at all
    {"ticker": "KEPT", "value_score": 90.0, "cutoff_value_score": 49.2},
]
_previous = [{"ticker": "KEPT", "value_score": 90.0}]

with mock.patch.object(scan_store, "list_saved_universes", return_value=[]):
    _changes = te.pool_changes(current=_current, previous=_previous, excluded={}, candidates={})

_new_by_ticker = {d["ticker"]: d for d in _changes["new"]}
check("[1a] 'new' holds exactly the 3 tickers present in current but not previous",
      set(_new_by_ticker) == {"NEWCO", "NONUMS", "PARTIAL"})
check("[1b] NEWCO's dict carries its real value_score (55.3) and cutoff (49.2)",
      _new_by_ticker["NEWCO"] == {"ticker": "NEWCO", "value_score": 55.3, "cutoff": 49.2})
check("[1c] NONUMS (both fields explicitly None on the row) -> both None, never fabricated",
      _new_by_ticker["NONUMS"] == {"ticker": "NONUMS", "value_score": None, "cutoff": None})
check("[1d] PARTIAL (value_score present, cutoff_value_score key entirely absent) -> "
      "value_score real, cutoff None (never 0 or a fabricated number)",
      _new_by_ticker["PARTIAL"] == {"ticker": "PARTIAL", "value_score": 60.0, "cutoff": None})
check("[1e] KEPT (present in both current and previous) is NOT in 'new'",
      "KEPT" not in _new_by_ticker)
check("[1f] 'dropped' is still a plain list (unaffected by this task)",
      isinstance(_changes["dropped"], list))


# ======================================================================
# PART 2 (item 2): the new-chip tooltip text - real values + gap, and
# the no-numbers fallback - EN + ES.
# ======================================================================
for _lang, _above_word, _entered_word in [("en", "above", "Entered"), ("es", "encima", "Entró")]:
    _text_with_values = tr._new_chip_reason_text(_new_by_ticker["NEWCO"], _lang)
    check(f"[2a-{_lang}] names the real Value Score (55.3)", "55.3" in _text_with_values)
    check(f"[2b-{_lang}] names the real cut-off (49.2)", "49.2" in _text_with_values)
    check(f"[2c-{_lang}] names the correct gap (55.3 - 49.2 = +6.1), signed",
          "+6.1" in _text_with_values)
    check(f"[2d-{_lang}] uses the 'above the cut-off' wording ({_above_word!r})",
          _above_word in _text_with_values)

    _text_missing_both = tr._new_chip_reason_text(_new_by_ticker["NONUMS"], _lang)
    check(f"[2e-{_lang}] with both values missing, falls back to the no-numbers wording "
          f"({_entered_word!r}), never a fabricated score/cutoff/gap",
          _entered_word in _text_missing_both
          and "None" not in _text_missing_both and "none" not in _text_missing_both.lower())
    check(f"[2f-{_lang}] the no-numbers fallback never names a Value Score/cut-off/gap figure "
          "(it may still say 'Top 200' as a fixed, non-data phrase)",
          "55.3" not in _text_missing_both and "49.2" not in _text_missing_both
          and "6.1" not in _text_missing_both)

    _text_missing_cutoff = tr._new_chip_reason_text(_new_by_ticker["PARTIAL"], _lang)
    check(f"[2g-{_lang}] with only cutoff missing, STILL falls back to the no-numbers "
          "wording (never half a sentence with one real number and a fabricated other)",
          _entered_word in _text_missing_cutoff and "60.0" not in _text_missing_cutoff)

# Same formatting convention as the dropped "below_cutoff" text (1
# decimal place, confirmed directly against _dropped_reason_text()).
_dropped_style = tr._dropped_reason_text(
    {"ticker": "X", "reason_kind": "below_cutoff", "value_score": 47.8, "cutoff": 49.2}, "en")
check("[2h] the dropped text's own number formatting is 1 decimal place (47.8/49.2)",
      "47.8" in _dropped_style and "49.2" in _dropped_style)
_new_style_same_numbers = tr._new_chip_reason_text(
    {"ticker": "Y", "value_score": 47.8, "cutoff": 49.2}, "en")
check("[2i] the new-chip text uses that SAME 1-decimal formatting for identical inputs",
      "47.8" in _new_style_same_numbers and "49.2" in _new_style_same_numbers)


# ======================================================================
# PART 3 (item 3): _changes_strip() end to end - the new chip's
# tooltip actually reaches the rendered HTML (title attribute), and
# dropped chips are completely unaffected by this task.
# ======================================================================
_captured_markdown = []


def _capture_markdown(text, **kwargs):
    _captured_markdown.append(text)


_strip_rows = [_mk_row("ANYROW", score_row={"not_rated": False, "composite": 70.0}, value_score=80.0)]
_fixture_changes = {
    "new": [
        {"ticker": "NEWCO", "value_score": 55.3, "cutoff": 49.2},
        {"ticker": "NONUMS", "value_score": None, "cutoff": None},
    ],
    "dropped": [
        {"ticker": "DROPCO", "reason_kind": "below_cutoff", "value_score": 44.0, "cutoff": 49.2},
    ],
}
with mock.patch.object(tr, "st") as _fake_st, \
     mock.patch.object(te, "pool_changes", return_value=_fixture_changes), \
     mock.patch.object(ai_auth_state, "is_failing", return_value=False):
    _fake_st.markdown.side_effect = _capture_markdown
    _fake_st.caption.side_effect = lambda *a, **k: None
    tr._changes_strip(_strip_rows, "en")
_strip_html = "".join(_captured_markdown)

check("[3a] NEWCO appears as a chip in the strip", ">NEWCO<" in _strip_html)
check("[3b] NEWCO's chip carries a title= tooltip with its real score/cutoff/gap",
      "title='" in _strip_html and "55.3" in _strip_html and "49.2" in _strip_html
      and "+6.1" in _strip_html)
check("[3c] NONUMS appears as a chip too, with the no-numbers fallback tooltip",
      ">NONUMS<" in _strip_html
      and i18n.t("top100.changes_strip_reason_new_unknown", "en") in _strip_html)
check("[3d] DROPCO's dropped-chip tooltip is completely unaffected by this task "
      "(still the TASK 83 below_cutoff wording with its own real numbers)",
      ">DROPCO<" in _strip_html and "44.0" in _strip_html
      and "top 200 cut-off" in _strip_html)
check("[3e] no pool_changes() caller crashed on the new dict shape - the whole strip "
      "rendered without raising", True)


# ======================================================================
# PART 4: zero Anthropic calls (this task is pure formatting/rendering).
# ======================================================================
import anthropic

with mock.patch.object(anthropic, "Anthropic") as _mock_anthropic:
    with mock.patch.object(scan_store, "list_saved_universes", return_value=[]):
        _ = te.pool_changes(current=_current, previous=_previous, excluded={}, candidates={})
    for _lang in ("en", "es"):
        _ = tr._new_chip_reason_text(_new_by_ticker["NEWCO"], _lang)
        _ = tr._new_chip_reason_text(_new_by_ticker["NONUMS"], _lang)
check("[4a] anthropic.Anthropic was never constructed", _mock_anthropic.call_count == 0)
check("[4b] ...and never called at all", _mock_anthropic.return_value.messages.create.call_count == 0)


print(f"\nTASK 89 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 89 (NEW-CHIP SCORE/CUT-OFF TOOLTIP) FIXTURES PASSED")
