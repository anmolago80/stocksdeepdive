"""
TASK 128 (Director-directed, 30 Dec 2026) - root cause of test_director_
task121a_signal_record's own Fix-b..g failures (and the sweep's own
broader "parallel-sweep flakes"): any test that `import app`s starts
app.py's own REAL background scheduler thread at module level
(_start_background_scheduler() -> scheduler_engine.start_with_retry()),
unconditional, never gated on anything test-aware. SCHEDULER_ENABLED
defaults to "true" in production (scheduler_engine._cfg()), so a test
run that crosses a real job's own due time (e.g. 03:00 UTC for signal_
record) lets that REAL worker thread take the REAL cross-process job-
lock file on the shared RAILWAY_VOLUME_MOUNT_PATH this sweep's tests
share - a concurrent test in the same sweep run that calls that job's
own "is it due" helper directly then sees "another process already
holds the lock" and fails. Proof (Director's own): SCHEDULER_ENABLED=
false -> 57/57; 77 of 82 test files that import app don't set it.

Fix (tests only, never production code): tests/_network_stub/
sitecustomize.py now does os.environ.setdefault("SCHEDULER_ENABLED",
"false") - same subprocess-based verification technique test_director_
overnight_task6_no_network_sweep.py already established for this exact
file, since sitecustomize.py only actually runs via Python's own site
module at FRESH interpreter startup (not a plain re-import inside an
already-running process).

Run: python3 tests/test_director_task128_scheduler_enabled_default.py
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STUB_DIR = os.path.join(REPO_ROOT, "tests", "_network_stub")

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
# CHECK 1: with the stub's directory on PYTHONPATH and SCHEDULER_ENABLED
# unset beforehand, a fresh interpreter sees it defaulted to "false".
# ======================================================================
_env_unset = dict(os.environ)
_env_unset.pop("SCHEDULER_ENABLED", None)
_env_unset["PYTHONPATH"] = STUB_DIR + os.pathsep + _env_unset.get("PYTHONPATH", "")
_proc1 = subprocess.run(
    [sys.executable, "-c", "import os; print(f'VALUE={os.environ.get(\"SCHEDULER_ENABLED\")!r}')"],
    env=_env_unset, capture_output=True, text=True, timeout=30,
)
check("[1a] with the stub on PYTHONPATH and SCHEDULER_ENABLED unset, a fresh "
      "interpreter defaults it to 'false'",
      _proc1.returncode == 0 and "VALUE='false'" in _proc1.stdout)

# ======================================================================
# CHECK 2: a test that explicitly sets SCHEDULER_ENABLED itself (before
# the stub's own setdefault() ever runs) is never overridden by it.
# ======================================================================
_env_preset = dict(os.environ)
_env_preset["SCHEDULER_ENABLED"] = "true"
_env_preset["PYTHONPATH"] = STUB_DIR + os.pathsep + _env_preset.get("PYTHONPATH", "")
_proc2 = subprocess.run(
    [sys.executable, "-c", "import os; print(f'VALUE={os.environ.get(\"SCHEDULER_ENABLED\")!r}')"],
    env=_env_preset, capture_output=True, text=True, timeout=30,
)
check("[2a] a value already set in the environment before interpreter startup "
      "(e.g. a test that deliberately wants the scheduler enabled) is never "
      "overridden by the stub's own setdefault()",
      _proc2.returncode == 0 and "VALUE='true'" in _proc2.stdout)

# ======================================================================
# CHECK 3: WITHOUT the stub's directory on PYTHONPATH, SCHEDULER_ENABLED
# is untouched (stays unset) - this fix only ever takes effect under
# tests/run_sweep.sh, never a plain direct test run or production.
# ======================================================================
_env_without_stub = dict(os.environ)
_env_without_stub.pop("SCHEDULER_ENABLED", None)
_env_without_stub.pop("PYTHONPATH", None)
_proc3 = subprocess.run(
    [sys.executable, "-c", "import os; print(f'VALUE={os.environ.get(\"SCHEDULER_ENABLED\")!r}')"],
    env=_env_without_stub, capture_output=True, text=True, timeout=30,
)
check("[3a] without the stub's directory on PYTHONPATH, SCHEDULER_ENABLED "
      "stays unset (None) - a plain direct test run or production is unaffected",
      _proc3.returncode == 0 and "VALUE=None" in _proc3.stdout)

# ======================================================================
# CHECK 4: end-to-end - under the stub, scheduler_engine._cfg()["enabled"]
# reads False (the actual gate the real scheduler loop checks before
# ever touching a job lock - see scheduler_engine._loop()'s own
# "if cfg['enabled']:" line), closing the real root cause.
# ======================================================================
_env_e2e = dict(os.environ)
_env_e2e.pop("SCHEDULER_ENABLED", None)
_env_e2e["PYTHONPATH"] = STUB_DIR + os.pathsep + _env_e2e.get("PYTHONPATH", "")
_probe_e2e = f"""
import sys
sys.path.insert(0, {REPO_ROOT!r})
import scheduler_engine
print(f"ENABLED={{scheduler_engine._cfg()['enabled']!r}}")
"""
_proc4 = subprocess.run([sys.executable, "-c", _probe_e2e], env=_env_e2e,
                        capture_output=True, text=True, timeout=30)
check("[4a] end-to-end: scheduler_engine._cfg()['enabled'] reads False under the "
      "stub with no explicit override - the real scheduler loop's own job-due "
      "check never fires, so no real job lock is ever taken during a test run",
      _proc4.returncode == 0 and "ENABLED=False" in _proc4.stdout)

# ======================================================================
# CHECK 5: production code is untouched - no .py file outside tests/
# references SCHEDULER_ENABLED's default differently; the stub's own
# fix lives ONLY in tests/_network_stub/sitecustomize.py.
# ======================================================================
with open(os.path.join(STUB_DIR, "sitecustomize.py")) as f:
    _stub_src = f.read()
check("[5a] the fix lives in tests/_network_stub/sitecustomize.py, using "
      "setdefault() (never a plain assignment, which would override a test's "
      "own deliberate choice)",
      'os.environ.setdefault("SCHEDULER_ENABLED", "false")' in _stub_src)

_production_hits = []
for _fname in os.listdir(REPO_ROOT):
    if not _fname.endswith(".py"):
        continue
    _fpath = os.path.join(REPO_ROOT, _fname)
    if not os.path.isfile(_fpath):
        continue
    with open(_fpath, encoding="utf-8", errors="ignore") as _f:
        if "_network_stub" in _f.read():
            _production_hits.append(_fname)
check("[5b] no production .py file (repo root) references tests/_network_stub at all",
      _production_hits == [])


print(f"\nTASK 128 SCHEDULER_ENABLED DEFAULT RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
