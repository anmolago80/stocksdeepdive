"""
TASK 129 PART A (Director-directed, urgent, 30 Dec 2026) - live Admin
dashboard crash: NameError: name '_task126_news_window_due_count' is
not defined at app.py:36563 in _render_task122_live_check_admin_panel
(from page_admin_dashboard). Root cause: this session's own merge-
conflict resolution between task126-review and task127-review kept
the "Setback news window test" section's RENDERING code but deleted
the 4 function bodies it calls (_task126_news_window_due_count,
_task126_result_cell, _task126_news_window_test_summary, _run_task126_
setback_news_window_test) - confirmed by diffing against the original
TASK 126 commit (7376dd8), where these 4 were first written and still
exist unmodified. Restored here byte-for-byte from that commit.

This file covers BOTH of PART A's own test requirements:
  1. An undefined-name check (pyflakes) over every top-level .py file -
     the check that would have caught this bug at write time, now run
     as a test so it can never ship again.
  2. An AppTest that renders the FULL admin dashboard as owner (every
     tab, including actually clicking the "Show cost estimate" button
     that crashed live - a NameError inside a function body only
     surfaces when that line actually executes, so merely rendering
     the page without clicking it would NOT have caught this bug).
     This test fails on main (pre-fix) and passes after the fix.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task129_part_a_admin_crash_fix.py
"""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

TESTVOL = tempfile.mkdtemp(prefix="task129_parta_test_")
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


# ======================================================================
# PART 1: undefined-name check (pyflakes) over every top-level .py file
# - the check that would have caught this bug at write time.
# ======================================================================
print("PART 1: undefined-name check (pyflakes) over every top-level .py file")

_top_level_py = sorted(
    f for f in os.listdir(REPO_ROOT)
    if f.endswith(".py") and os.path.isfile(os.path.join(REPO_ROOT, f))
)
_proc = subprocess.run(
    [sys.executable, "-m", "pyflakes"] + _top_level_py,
    cwd=REPO_ROOT, capture_output=True, text=True, timeout=120,
)
_undefined_lines = [
    line for line in (_proc.stdout + _proc.stderr).splitlines()
    if "undefined name" in line
]
check("[1a] pyflakes runs over every top-level .py file without crashing "
      "(the tool itself is available and invocable)",
      _proc.returncode in (0, 1))  # pyflakes exits 1 when it reports anything
check(f"[1b] no 'undefined name' is reported anywhere in the repo's own "
      f"top-level .py files (found: {_undefined_lines})",
      _undefined_lines == [])

# Specifically confirm the 4 TASK 126 functions this bug deleted are
# each defined exactly once in app.py (not just called).
import ast

with open(os.path.join(REPO_ROOT, "app.py")) as f:
    _app_tree = ast.parse(f.read())
_top_level_defs = {n.name for n in ast.walk(_app_tree) if isinstance(n, ast.FunctionDef)}
for _fn_name in ("_task126_news_window_due_count", "_task126_result_cell",
                 "_task126_news_window_test_summary", "_run_task126_setback_news_window_test"):
    check(f"[1c] {_fn_name}() is defined in app.py (the exact function this bug deleted)",
          _fn_name in _top_level_defs)


# ======================================================================
# PART 2: AppTest - render the FULL admin dashboard as owner, every
# tab, including clicking "Show cost estimate" (the exact crash site).
# ======================================================================
print()
print("PART 2: AppTest - full admin dashboard render, every tab, as owner")

from streamlit.testing.v1 import AppTest

_SCRIPT = f"""
import os, sys
sys.path.insert(0, {REPO_ROOT!r})
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = {TESTVOL!r}
import ai_gate
import paywall_engine

ai_gate.is_owner = lambda email: True
paywall_engine.current_user_email = lambda: "owner@test"

import app
app.page_admin_dashboard()
"""

_TABS = [
    "\U0001F4CA Site & jobs", "\U0001F6E0 Admin tools",
    "\U0001F50D Code verification", "\U0001F9EA Scoring previews",
    "\U0001F504 Updates",
]


def _fresh_at():
    at = AppTest.from_string(_SCRIPT, default_timeout=60)
    at.run()
    return at


_at_initial = _fresh_at()
check("[2a] the admin dashboard's default (first) tab renders with no exception",
      _at_initial.exception == [])

for _tab in _TABS:
    at = _fresh_at()
    _radio = at.radio(key="admin_dashboard_tab")
    _radio.set_value(_tab)
    at.run()
    check(f"[2b] tab {_tab!r} renders with no exception",
          at.exception == [])

# ======================================================================
# PART 3: the EXACT live crash reproduction - select "Admin tools",
# click "Show cost estimate" (key="_t126_nw_estimate_btn"), confirm no
# NameError. This is the ONLY way to actually exercise the crash site:
# a NameError inside a function body is a runtime error, not a syntax
# error - it never surfaces just from importing/rendering the page,
# only when the button's own click-handler body actually executes.
# ======================================================================
print()
print("PART 3: the exact live crash reproduction - click 'Show cost estimate'")

at = _fresh_at()
at.radio(key="admin_dashboard_tab").set_value("\U0001F6E0 Admin tools")
at.run()
check("[3a] 'Admin tools' tab (pre-click) renders with no exception",
      at.exception == [])

_estimate_btn = at.button(key="_t126_nw_estimate_btn")
check("[3b] the 'Show cost estimate' button (the exact live crash site) "
      "is actually present on this tab", _estimate_btn is not None)

_estimate_btn.click()
at.run()
check("[3c] clicking 'Show cost estimate' does NOT raise NameError - "
      "this is the exact live crash this task fixes "
      f"(exception: {at.exception})",
      at.exception == [])
check("[3d] the estimate count ends up in session_state (the button's own "
      "click handler actually ran to completion, not just 'didn't crash')",
      "_t126_nw_estimate_count" in at.session_state)


print(f"\nTASK 129 PART A ADMIN CRASH FIX RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
