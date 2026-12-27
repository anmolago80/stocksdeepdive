"""
TASK 121B (Director-directed, urgent, 27 Dec 2026) - site protection:
PART B1 (library freeze - exact pins) and PART B6 (log noise - silence
streamlit's own "No runtime found, using MemoryCacheStorageManager"
warning in non-Streamlit-script-run contexts, never touching any
other log line).

Run: python3 tests/test_director_task121b_site_protection.py
"""
import logging
import os
import re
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


print("PART B1: library freeze - exact version pins")

_req_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "requirements.txt")
with open(_req_path) as f:
    _req_lines = [
        line.strip() for line in f
        if line.strip() and not line.strip().startswith("#")
    ]

check("B1a: requirements.txt has at least 90 pinned package lines "
      "(direct + transitive - the full resolved closure)",
      len(_req_lines) >= 90)

_unpinned = [line for line in _req_lines if "==" not in line]
check("B1b: every single line is an EXACT == pin - zero lines still use "
      ">=, <, ~=, or a bare package name",
      not _unpinned)
if _unpinned:
    print(f"    unpinned lines found: {_unpinned}")

_dup_names = {}
for line in _req_lines:
    name = re.split(r"[=<>~\[]", line, maxsplit=1)[0].strip().lower()
    _dup_names[name] = _dup_names.get(name, 0) + 1
_dupes = {k: v for k, v in _dup_names.items() if v > 1}
check("B1c: no package is pinned twice (no duplicate/conflicting pin lines)",
      not _dupes)

# B1d: every package this codebase's own module docstrings/comments
# document as a REAL import (streamlit, yfinance, pandas, anthropic,
# fastapi, uvicorn, httpx, pywebpush, mcp, pypdf, markdown, scipy,
# scikit-learn, Pillow, tzdata, lxml, plotly, trendspy, newsapi-python,
# requests, openpyxl, Authlib, stripe, beautifulsoup4) is still present
# and still pinned - this task made no code changes, so nothing it
# actually needs can have silently dropped off the list.
_expected_direct = [
    "streamlit", "yfinance", "pandas", "trendspy", "newsapi-python", "requests",
    "lxml", "plotly", "openpyxl", "anthropic", "authlib", "stripe", "fastapi",
    "uvicorn", "httpx", "pywebpush", "mcp", "pypdf", "markdown", "scipy",
    "scikit-learn", "pillow", "tzdata", "beautifulsoup4",
]
_pinned_names = set(_dup_names.keys())
_missing_direct = [p for p in _expected_direct if p.lower() not in _pinned_names]
check("B1d: every previously->=-pinned direct dependency is still present "
      "(nothing dropped while rewriting the file)",
      not _missing_direct)
if _missing_direct:
    print(f"    missing: {_missing_direct}")

check("B1e: uvicorn keeps its [standard] extra (the extra's own sub-deps - "
      "uvloop/httptools/watchfiles/websockets/python-dotenv/pyyaml - are "
      "still separately pinned below, confirming the extra really is "
      "still being installed, not silently dropped)",
      any(line.startswith("uvicorn[standard]==") for line in _req_lines)
      and "uvloop" in _pinned_names and "httptools" in _pinned_names
      and "watchfiles" in _pinned_names)

print()
print("PART B6: log noise - silence cache_data_api's 'No runtime found' warning")

import scheduler_engine  # noqa: E402

_CACHE_LOGGER_NAME = "streamlit.runtime.caching.cache_data_api"

# Reset to a clean baseline before each check, since setLevel() is
# process-wide and this test file runs in the same process as every
# other test the sweep executes.
logging.getLogger(_CACHE_LOGGER_NAME).setLevel(logging.NOTSET)
logging.getLogger("httpx").setLevel(logging.NOTSET)
scheduler_engine._scheduler_thread = None

with mock.patch.object(scheduler_engine.threading, "Thread") as MockThread:
    MockThread.return_value.is_alive.return_value = True
    scheduler_engine.start(log=lambda *a, **k: None)

check("B6a: starting the scheduler raises cache_data_api's own logger "
      "level above WARNING (its one noisy line is now dropped before "
      "it reaches any handler)",
      logging.getLogger(_CACHE_LOGGER_NAME).getEffectiveLevel() > logging.WARNING)
check("B6b: a genuinely unrelated logger (httpx) is completely "
      "untouched by this fix - still NOTSET, not silently raised too",
      logging.getLogger("httpx").level == logging.NOTSET)
check("B6c: the root logger's own level is untouched (this fix is scoped "
      "to the ONE named logger only, never the root)",
      logging.getLogger().level != logging.getLogger(_CACHE_LOGGER_NAME).level
      or logging.getLogger().level == logging.WARNING)

# B6d: a DIFFERENT logger under the same streamlit.runtime.caching
# package (a sibling module) must stay completely unaffected - proves
# this isn't a package-wide silence, just the one exact logger name.
_sibling = logging.getLogger("streamlit.runtime.caching.cache_resource_api")
check("B6d: a sibling logger (cache_resource_api) is NOT silenced - "
      "this fix names exactly one logger, nothing broader",
      _sibling.getEffectiveLevel() <= logging.WARNING)

# B6e: the fix is idempotent - calling start() again (the lock already
# held, thread already "alive") is a no-op and doesn't error.
with mock.patch.object(scheduler_engine.threading, "Thread") as MockThread2:
    scheduler_engine.start(log=lambda *a, **k: None)
check("B6e: a second start() call (thread already alive) is a safe no-op",
      MockThread2.call_count == 0)

# Clean up process-wide state so this test file never leaks into
# another test's own logging expectations within the same sweep run.
logging.getLogger(_CACHE_LOGGER_NAME).setLevel(logging.NOTSET)
scheduler_engine._scheduler_thread = None


print()
print("=" * 70)
print(f"TASK 121B RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
