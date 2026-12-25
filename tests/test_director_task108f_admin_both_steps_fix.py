"""
TASK 108F (Director-directed, 25 Dec 2026) - live crash in the Admin
"Temporary setback - both steps (TASK 108B)" panel's "Run both steps"
button: AttributeError, module 'temp_setback_engine' has no attribute
'_weekly_closes_as_price_rows' (app.py's _temp_setback_108b_run()).

Root cause: the 108B Director fix round (eb18f1d) renamed that function
to _weekly_raw_closes_as_price_rows() and switched the nightly job onto
RAW weekly closes from temp_setback_store.get_weekly_raw_closes_many(),
but this one admin panel still called the OLD name and read ADJUSTED
closes from industries_store.get_weekly_closes_many() instead - nothing
caught it because no test ever actually EXECUTED this function; the
only existing coverage was a static "is it called at all" source-text
check (test_director_task108b_temp_setback.py [8l]).

Covers:
  1. The new shared temp_setback_engine.price_rows_for() - the same
     stored-RAW-closes resolution run_step1_nightly() already used,
     now reusable by both callers.
  2. A generic static safety check: every `module.attribute` reference
     app.py (and the "our own" modules it imports) makes to one of our
     OWN modules must actually exist on that real, imported module -
     the exact class of bug this task fixes, guarded against recurring
     anywhere else in the codebase, not just this one call site.
  3. _temp_setback_108b_run() executed end to end (no network) for a
     passing and a failing ticker.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task108f_admin_both_steps_fix.py
"""
import ast
import importlib
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task108f_test_")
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


import app as _app
import temp_setback_ai_engine as tsa
import temp_setback_engine as tse
import temp_setback_store as tss
import temporary_setback as ts

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ======================================================================
# PART 1: temp_setback_engine.price_rows_for() - the new shared
# per-ticker price-row resolver (stored RAW closes only, never a live
# call itself).
# ======================================================================
print("PART 1: temp_setback_engine.price_rows_for()")

tss.save_weekly_raw_closes("WITHDATA", [
    (__import__("datetime").date(2026, 1, 5), 90.0, 92.0),
    (__import__("datetime").date(2026, 1, 12), 88.0, 89.0),
])
_rows = tse.price_rows_for(["WITHDATA", "NODATA"])
check(f"[1a] a ticker with stored weekly raw closes gets real price_rows - got {_rows.get('WITHDATA')}",
      _rows.get("WITHDATA") == [("2026-01-05", 90.0, 92.0), ("2026-01-12", 88.0, 89.0)])
check("[1b] a ticker with nothing stored gets None (never [], never an exception)",
      _rows.get("NODATA") is None)
check("[1c] run_step1_nightly() itself now calls the shared price_rows_for(), not its own inline "
      "get_weekly_raw_closes_many()+_weekly_raw_closes_as_price_rows() pair",
      "price_rows_for(tickers)" in open(os.path.join(_REPO_ROOT, "temp_setback_engine.py")).read())


# ======================================================================
# PART 2: generic static safety check - every module.attribute
# reference app.py and "our own" imported modules make to one of OUR
# modules must exist on the real, imported target. Proven against a
# DELIBERATELY broken reference first (so a silent no-op detector could
# never pass this test by finding nothing), then run for real.
# ======================================================================
print("PART 2: static module.attribute existence check")

_SKIP_OWN_MODULE_PREFIXES = ("test_",)


def _own_modules():
    return {
        fn[:-3] for fn in os.listdir(_REPO_ROOT)
        if fn.endswith(".py") and not fn.startswith(_SKIP_OWN_MODULE_PREFIXES)
    }


def _import_aliases(tree, own_modules):
    """{alias: real_module_name} for every `import X` / `import X as Y`
    anywhere in `tree` (module level or inside a function body - this
    codebase imports its own modules locally inside admin functions
    constantly, e.g. _temp_setback_108b_run() itself), for X in
    own_modules. `from X import Y` deliberately excluded - that binds Y
    directly, never produces an `X.Y` attribute-access site."""
    aliases = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for n in node.names:
                mod_name = n.name.split(".")[0]
                if mod_name in own_modules:
                    aliases[n.asname or n.name] = mod_name
    return aliases


def _attribute_refs(tree, aliases):
    """{(alias, attr): [lineno, ...]} for every bare Name(alias).attr
    reference - deliberately not chased through longer chains
    (x.y.z) or non-Name bases, which this codebase's own `import X`/
    `X.attr` style never produces for a MODULE reference anyway."""
    refs = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            alias = node.value.id
            if alias in aliases:
                refs.setdefault((alias, node.attr), []).append(getattr(node, "lineno", None))
    return refs


def _check_file_for_broken_refs(path, own_modules):
    """[(path, alias, real_module_name, attr, [linenos]), ...] - every
    module.attribute reference in `path` to one of our own modules
    where the real, actually-imported target module doesn't have that
    attribute. A target module that itself fails to import in this
    sandbox (e.g. needs network at import time) is skipped silently -
    checking ITS OWN imports is this same function's job when IT is the
    file under test, not this call's."""
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src, filename=path)
    aliases = _import_aliases(tree, own_modules)
    refs = _attribute_refs(tree, aliases)
    violations = []
    for (alias, attr), linenos in refs.items():
        real_module_name = aliases[alias]
        try:
            real_module = importlib.import_module(real_module_name)
        except Exception:
            continue
        if not hasattr(real_module, attr):
            violations.append((path, alias, real_module_name, attr, linenos))
    return violations


_own_mods = _own_modules()

# Prove the detector actually detects: a deliberately-broken reference
# in a throwaway temp file must be caught, not silently waved through.
_tmp_bad = os.path.join(tempfile.mkdtemp(prefix="task108f_bad_"), "bad_ref_check.py")
with open(_tmp_bad, "w") as f:
    f.write("import temp_setback_engine\ntemp_setback_engine._this_attribute_does_not_exist_anywhere()\n")
_self_test_violations = _check_file_for_broken_refs(_tmp_bad, _own_mods)
check(f"[2a] the detector itself catches a deliberately broken reference - got {_self_test_violations}",
      len(_self_test_violations) == 1 and _self_test_violations[0][3] == "_this_attribute_does_not_exist_anywhere")

# Now run it for real across app.py and every "our own" module it
# imports (one level - app.py imports a great many modules; checking
# each of THOSE for broken references to each other too, not just
# app.py's own references, since the same bug could just as easily
# have lived one level down).
_app_tree = ast.parse(open(os.path.join(_REPO_ROOT, "app.py"), encoding="utf-8").read(), filename="app.py")
_app_level_aliases = _import_aliases(_app_tree, _own_mods)
_files_to_check = {"app.py"} | {f"{m}.py" for m in set(_app_level_aliases.values())
                                  if os.path.exists(os.path.join(_REPO_ROOT, f"{m}.py"))}

_all_violations = []
for _fn in sorted(_files_to_check):
    _all_violations.extend(_check_file_for_broken_refs(os.path.join(_REPO_ROOT, _fn), _own_mods))

check(f"[2b] zero broken module.attribute references across app.py and every module it directly "
      f"imports - got {_all_violations}",
      _all_violations == [])
check("[2c] the exact original bug (temp_setback_engine._weekly_closes_as_price_rows) is gone - "
      "no live call of that name anywhere in app.py (a comment mentioning the old, now-nonexistent "
      "name while explaining the fix is fine; an actual call site is not)",
      not any(v[2] == "temp_setback_engine" and v[3] == "_weekly_closes_as_price_rows" for v in _all_violations)
      and "temp_setback_engine._weekly_closes_as_price_rows(" not in
          open(os.path.join(_REPO_ROOT, "app.py")).read())


# ======================================================================
# PART 3: _temp_setback_108b_run() end to end (no network), a passing
# and a failing ticker.
# ======================================================================
print("PART 3: _temp_setback_108b_run() end to end")

_PASS_RESULT = {
    "ticker": "PASSER", "as_of": "2026-12-25", "applicable": True, "not_applicable_reason": None,
    "overall": "pass", "checks": {c: {"pass": True, "detail": "ok"} for c in ts.CHECK_ORDER}, "notes": [],
}
_FAIL_RESULT = {
    "ticker": "FAILER", "as_of": "2026-12-25", "applicable": True, "not_applicable_reason": None,
    "overall": "fail", "checks": {c: {"pass": (c != "price_fall"), "detail": "ok"} for c in ts.CHECK_ORDER},
    "notes": [],
}


def _fake_check(ticker, as_of=None, log=print, price_rows=None):
    return _PASS_RESULT if ticker == "PASSER" else _FAIL_RESULT


with mock.patch.object(tse, "assessed_universe", return_value={
        "PASSER": {"company_name": "Passer Co", "source_tabs": {"top_200"}},
        "FAILER": {"company_name": "Failer Co", "source_tabs": {"top_200"}},
     }), \
     mock.patch.object(ts, "check", side_effect=_fake_check), \
     mock.patch.object(tsa, "run_company_refresh",
                        return_value={"ok": True, "judged_lasting": False}) as _mock_refresh:
    _result = _app._temp_setback_108b_run(["PASSER", "FAILER"], log=lambda *a, **k: None)

check(f"[3a] both tickers appear in the result rows - got {[r['ticker'] for r in _result['rows']]}",
      {r["ticker"] for r in _result["rows"]} == {"PASSER", "FAILER"})
_passer_row = next(r for r in _result["rows"] if r["ticker"] == "PASSER")
_failer_row = next(r for r in _result["rows"] if r["ticker"] == "FAILER")
check("[3b] the passing ticker's step1 overall is 'pass'", _passer_row["step1"]["overall"] == "pass")
check("[3c] the passing ticker got a Step 2 AI call (run_company_refresh was invoked for it)",
      _mock_refresh.call_count >= 1 and _mock_refresh.call_args_list[0].args[0] == "PASSER")
check("[3d] the passing ticker's step2 result is populated", _passer_row["step2"] is not None)
check("[3e] the failing ticker's step1 overall is 'fail'", _failer_row["step1"]["overall"] == "fail")
check("[3f] the failing ticker got NO Step 2 AI call (never invoked for it)",
      all(c.args[0] != "FAILER" for c in _mock_refresh.call_args_list))
check("[3g] the failing ticker's step2 is None", _failer_row["step2"] is None)

_saved_passer = tss.get_check_result("PASSER")
check("[3h] Step 1 results are actually persisted through temp_setback_store (same writes the "
      "real nightly job uses)",
      _saved_passer is not None and _saved_passer.get("overall") == "pass")


print(f"\nTASK 108F RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("ALL TASK 108F FIXTURES PASSED")
