"""
TASK 129 PART E (Director-directed, 30 Dec 2026) - "Headline relevance
check" display bug. Live: the first VALE "Kept" headline was shown one
character per line ("V a l e S A ( V A L E . U S )"). Root cause: one
item is a plain string being iterated character by character instead
of a list item - exactly where "C6. Headline relevance check"'s own
display called "; ".join(row["kept_titles"][:10]) directly on
whatever row["kept_titles"]/row["dropped_titles"] turned out to be.
"; ".join() on a bare STRING silently iterates its own characters
(joining each with "; ") rather than raising - a silent footgun for
ANY string-shaped value, not just the exact live case.

Fix: _t127_hrc_title_list() - a normalizer called before every "; "
.join() in this display. A bare string is wrapped into a single-item
list (so a single title displays as ONE item, never its own
characters); anything already list-shaped passes through unchanged.

Test: a kept list whose first item is a string (the normal/correct
shape) displays as one real title, AND a kept value that IS itself a
bare string (the exact degenerate shape the live bug matches) also
displays correctly as one title - never character by character.

Run: python3 tests/test_director_task129_part_e_headline_display.py
"""
import inspect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app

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


# ======================================================================
# PART 1: _t127_hrc_title_list() - the normalizer itself.
# ======================================================================
print("PART 1: _t127_hrc_title_list() normalizer")

check("[1a] a kept list whose first (and only) item is a string - the "
      "normal/correct shape - passes through unchanged, as a 1-item list",
      app._t127_hrc_title_list(["Vale S.A. (VALE.US)"]) == ["Vale S.A. (VALE.US)"])
check("[1b] a kept list with MULTIPLE string items passes through unchanged",
      app._t127_hrc_title_list(["Vale rallies", "Vale cuts output", "Vale misses"])
      == ["Vale rallies", "Vale cuts output", "Vale misses"])
check("[1c] THE LIVE BUG'S OWN SHAPE: the value itself is a bare string "
      "(never wrapped in a list at all) - wrapped into a single-item list, "
      "so it displays as ONE title, not its own individual characters",
      app._t127_hrc_title_list("Vale S.A. (VALE.US)") == ["Vale S.A. (VALE.US)"])
check("[1d] an empty list stays an empty list (no crash, nothing to display)",
      app._t127_hrc_title_list([]) == [])
check("[1e] None normalizes to an empty list (defensive, never raises)",
      app._t127_hrc_title_list(None) == [])
check("[1f] an empty string normalizes to a single-item list containing "
      "just the empty string (never dropped silently, never iterated)",
      app._t127_hrc_title_list("") == [""])


# ======================================================================
# PART 2: the FIX actually prevents the EXACT live symptom end-to-end -
# proves what "; ".join() on a bare string alone would have produced,
# and that routing through the normalizer first fixes it.
# ======================================================================
print()
print("PART 2: end-to-end - what the live bug looked like, and that it's gone")

_bug_title = "Vale S.A. (VALE.US)"
_buggy_output = "; ".join(_bug_title)  # the EXACT live bug, reproduced directly
check("[2a] reproducing the EXACT live bug: joining a bare string directly "
      "(no normalizer) really does scatter it character-by-character - "
      f"this is what shipped live: {_buggy_output[:40]!r}...",
      _buggy_output.startswith("V; a; l; e"))

_fixed_output = "; ".join(app._t127_hrc_title_list(_bug_title)[:10])
check("[2b] the SAME bare string, routed through the normalizer first, "
      f"displays correctly as ONE title: {_fixed_output!r}",
      _fixed_output == "Vale S.A. (VALE.US)")

_fixed_list_output = "; ".join(app._t127_hrc_title_list([_bug_title])[:10])
check("[2c] a properly-list-shaped single-item kept list (the normal case) "
      "ALSO still displays correctly - the fix never breaks the already-"
      "correct path",
      _fixed_list_output == "Vale S.A. (VALE.US)")


# ======================================================================
# PART 3: source-level lock - the display actually calls the normalizer,
# for BOTH kept_titles and dropped_titles.
# ======================================================================
print()
print("PART 3: _render_...()'s own display calls the normalizer")

_whole_src = inspect.getsource(app)
check("[3a] the 'Kept' display routes row['kept_titles'] through "
      "_t127_hrc_title_list() before slicing/joining - TASK 137 PART B1 (Director-"
      "directed, owner-approved, 31 Dec 2026) moved this from st.write() to st.text() "
      "(byte-for-byte, no markdown reinterpretation) without changing the normalizer call",
      'st.text("Kept: " + "; ".join(_t127_hrc_title_list(row["kept_titles"])[:10]))'
      in _whole_src)
check("[3b] the 'Dropped' display routes row['dropped_titles'] through "
      "_t127_hrc_title_list() too - the same footgun applies to it (also moved to "
      "st.text() by TASK 137 PART B1)",
      'st.text("Dropped: " + "; ".join(_t127_hrc_title_list(row["dropped_titles"])[:10]))'
      in _whole_src)


print(f"\nTASK 129 PART E HEADLINE DISPLAY RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
