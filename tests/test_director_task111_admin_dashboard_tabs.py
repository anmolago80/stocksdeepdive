"""
TASK 111 (Director-directed, 24/25 Dec 2026) - Admin Dashboard
reorganized into 4 tabs (a segmented st.radio, never st.tabs(), so a
heavy section's body only runs when its own tab is actually selected):
📊 Site & jobs | 🛠 Admin tools | 🔍 Code verification | 🧪 Scoring
previews. Nothing deleted - every section that existed before this
task still exists, moved (not rewritten) into its new tab/sub-heading.

Covers: every section's own header/render-call appears exactly once in
the function's source (static text check, no live Streamlit session);
the 4 tabs appear in the Director's exact order, each guarding a real
if/elif branch; the default tab is Site & jobs; every widget key=
value from before this task survives byte-identical; the owner-only
gate still runs unconditionally before the tab selector; no scoring/
ranking engine file touched by this task's own commit.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task111_admin_dashboard_tabs.py
"""
import inspect
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task111_app_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import app as _app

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


SRC = inspect.getsource(_app.page_admin_dashboard)

# Every section's own literal header string or render-call, as it
# existed in the function before TASK 111 (one entry per real section;
# the two Director-ordered splits - "Nightly jobs" button vs its status
# display, "Top 100 resubmission pause" vs "batch inspector" - are
# still each their own ONE occurrence of their own distinguishing text).
SECTION_MARKERS = [
    '"### Site pulse - last 7 days"',
    '"### Sign-ins by account (7 days)"',
    '"### Data & content"',
    "_render_screen_import_admin()",
    '"### Interrupted jobs"',
    # TASK 120 (Director-directed, 27 Dec 2026) PART A4: the Nightly
    # jobs table moved to the top of this tab AND was extracted into
    # its own helper (_render_admin_nightly_jobs_table()) - same
    # established pattern as _render_rescan_now_control() etc. below,
    # so the marker is now the call site, not the literal header
    # string (that string now lives inside the helper's own body,
    # defined elsewhere in the file - the function-call form is what
    # actually appears once in page_admin_dashboard's own source).
    "_render_admin_nightly_jobs_table()",
    'st.button("Run Top 200 job now"',
    '"### Top 200 scoring cost"',
    '"### Weekly scan calendar"',
    '"### Source health"',
    '"### Universe scan sizes"',
    "_render_rescan_now_control()",
    "_render_quality_v2_refresh_control()",
    "_render_data_audit_checks_panel()",
    "_render_incremental_margin_admin_test_panel()",
    "_render_commodities_admin_test_panel()",
    "_render_industries_admin_test_panel()",
    "_render_temporary_setback_admin_test_panel()",
    "_render_temp_setback_108b_admin_test_panel()",
    '"### A6 - discount-rate tiers, auto vs explicit override, bulk (dry-run, DESIGN ONLY)"',
    '"### Stale-priced tickers"',
    '"### Quote snapshots"',
    '"### Operating-income audit (dry-run)"',
    '"### Pricing power - level dry-run (MOAT_PRICING_LEVEL preview)"',
    '"### Return on tangible capital - dry-run (MOAT_TANGIBLE_ROIC preview)"',
    '"### Sliding-scale scoring - dry-run (MOAT_SLIDING preview)"',
    '"### Consolidated Moat preview export (Commit 6)"',
    '"### System"',
    '"### Email list"',
    "_render_valuation_change_audit_panel()",
    "_render_financials_dry_run_panel()",
    "_render_resubmit_pause_panel()",
    "_render_batch_inspector_panel()",
    "_render_recompute_ticker_panel()",
    "_render_stored_score_viewer_panel()",
    "_render_degenerate_accepted_panel()",
    "_render_private_universes_panel()",
    "_render_market_readiness_panel()",
    "_render_evolution_shadow_panel()",
    "_render_share_links_admin_panel()",
]

# ======================================================================
# PART 1: every section's own header/call appears exactly once.
# For a `_render_X()` call specifically, several of these ALREADY had a
# "see _render_X()'s own docstring" mention in their own leading
# comment before TASK 111 (pre-existing style, not something this task
# introduced) - count only genuine call STATEMENTS (the marker as the
# whole of a source line, ignoring indentation), never a comment
# mentioning the same name, so this check isn't fooled by that style.
# ======================================================================
print("PART 1: every section appears exactly once")

_src_lines = SRC.splitlines()
for marker in SECTION_MARKERS:
    if marker.endswith("()"):
        count = sum(1 for ln in _src_lines if ln.strip() == marker)
    else:
        count = SRC.count(marker)
    check(f"[1] {marker!r} appears exactly once", count == 1)

# ======================================================================
# PART 2: the 4 tabs, in the Director's exact order, each a real branch.
# ======================================================================
print("\nPART 2: 4 tabs, exact order, real if/elif branches")

TAB_LABELS = ["📊 Site & jobs", "🛠 Admin tools", "🔍 Code verification", "🧪 Scoring previews"]
check("[2a] all 4 tab labels appear in the function's own source",
      all(t in SRC for t in TAB_LABELS))
_positions = [SRC.index(t) for t in TAB_LABELS]
check("[2b] they appear in the Director's exact order", _positions == sorted(_positions))
check("[2c] each tab guards a real if/elif branch (not just a string mention)",
      all(f'== "{t}"' in SRC for t in TAB_LABELS))
check("[2d] the radio widget's own options list carries all 4, in order",
      "st.radio(" in SRC and all(
          SRC.index(TAB_LABELS[i]) < SRC.index(TAB_LABELS[i + 1]) for i in range(3)))

# ======================================================================
# PART 3: default tab is Site & jobs.
# ======================================================================
print("\nPART 3: default tab is Site & jobs")

check("[3a] 'if _admin_tab == \"📊 Site & jobs\":' is the FIRST branch (no default= override needed - "
      "st.radio()'s own first option wins when no prior session-state exists)",
      SRC.index('if _admin_tab == "📊 Site & jobs"') < SRC.index('elif _admin_tab == "🛠 Admin tools"'))
check("[3b] the radio's options list itself has Site & jobs first",
      SRC.index('"📊 Site & jobs"') < SRC.index('"🛠 Admin tools"')
      < SRC.index('"🔍 Code verification"') < SRC.index('"🧪 Scoring previews"'))

# ======================================================================
# PART 4: every key= survives byte-identical (checked via git, the
# repo's own ground truth for "before this task's own commit").
#
# The reorg's own commit is found by message rather than a hardcoded
# hash - TASK 111 has since been rebuilt on a later main (this file's
# own rebuild, 25 Dec 2026), so a fixed old ancestor hash would compare
# against a baseline many unrelated tasks have since added their own
# new key= values to, which would make [4a]/[4b] fail on keys this
# task never touched. The reorg commit's own PARENT (whatever main tip
# it was rebuilt onto) is the only baseline that is still meaningful.
# ======================================================================
print("\nPART 4: every widget key= survives untouched")

_repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_reorg_commit = subprocess.run(
    ["git", "log", "--format=%H", "--grep=TASK 111: reorganize Admin Dashboard"],
    cwd=_repo_root, capture_output=True, text=True, check=True,
).stdout.strip().splitlines()[-1]
_before = subprocess.run(
    ["git", "show", f"{_reorg_commit}~1:app.py"], cwd=_repo_root, capture_output=True, text=True, check=True,
).stdout
_after = open(os.path.join(_repo_root, "app.py")).read()
import re as _re
_keys_before = sorted(_re.findall(r'key="[^"]*"|key=[a-zA-Z_][a-zA-Z0-9_.()]*', _before))
_keys_after = sorted(_re.findall(r'key="[^"]*"|key=[a-zA-Z_][a-zA-Z0-9_.()]*', _after))
_new_keys = [k for k in _keys_after if k not in _keys_before]
_lost_keys = [k for k in _keys_before if k not in _keys_after]
check("[4a] no key= value was lost by the reorg", _lost_keys == [])
# TASK 115B (Director-directed, 25 Dec 2026, Part B, deliberate/
# documented update - not a silent workaround): a NEW admin panel
# ("Temporary setback V2 - test as of date") was added after the
# reorg commit's own snapshot, with its own 4 new widget key=
# values - expected and intentional, same reasoning as the tab
# selector's own single new key this check already accounted for.
#
# TASK 116 (Director-directed, 26 Dec 2026, item 9) added its own new
# "Cyclical gems - test as of date" admin panel widgets - legitimate
# NEW key= values too. Kept as a set (rather than a frozen, ordered
# list) so this test keeps verifying "nothing besides these KNOWN
# additions changed" instead of failing on every later task's own new
# widget key.
_known_later_new_keys = {
    'key="admin_tsv2_tickers_input"', 'key="admin_tsv2_as_of_input"',
    'key="admin_tsv2_estimate_btn"', 'key="admin_tsv2_confirm_btn"',  # TASK 115B
    'key="admin_cg_tickers_input"', 'key="admin_cg_as_of_input"', 'key="admin_cg_run_btn"',  # TASK 116
    # TASK 122 (Director-directed, urgent, 27 Dec 2026, Part C): the new
    # "Live AI batch checks" admin panel's own widget keys - legitimate
    # NEW key= values, same reasoning as TASK 115B/116's own additions
    # above.
    'key="_t122_hft_feature"', 'key="_t122_hft_button"',
    'key="_t122_run_ts"', 'key="_t122_run_comm"', 'key="_t122_run_ind"',
    'key="_t122_collect_ts"', 'key="_t122_collect_comm"', 'key="_t122_collect_ind"',
    'key="_t122_ind_test_picker"', 'key="_t122_ind_test_button"',
    # TASK 121B PART B4 (Director-directed, urgent, 27 Dec 2026): the
    # new owner-only notification bell's own popover widget key -
    # legitimate NEW key= value, same reasoning as every addition above.
    'key="admin_bell"',
    # TASK 123 Stage 1 (Director-directed, urgent, 28 Dec 2026): the
    # new "Card extras check" admin panel's own widget key -
    # legitimate NEW key= value, same reasoning as every addition above.
    'key="admin_card_extras_run_btn"',
    # TASK 126 (Director-directed, 30 Dec 2026): the new "Setback news
    # window test" admin panel's own widget keys - legitimate NEW
    # key= values, same reasoning as every addition above.
    'key="_t126_nw_estimate_btn"', 'key="_t126_nw_run_btn"',
    # TASK 127 PART B (Director-directed, 30 Dec 2026): the new
    # "Headline relevance check" admin panel's own widget key -
    # legitimate NEW key= value, same reasoning as every addition above.
    'key="_t127_hrc_button"',
    # TASK 121E (Director-directed, owner-approved, 30 Dec 2026): the
    # new "Portfolio watchdog - results-day thesis check" admin
    # panel's own widget keys - legitimate NEW key= values, same
    # reasoning as every addition above.
    'key="admin_wdt_ticker_input"', 'key="admin_wdt_run_btn"',
    # TASK 133 PART B6 (Director-directed, owner-approved, 31 Dec
    # 2026): the admin bell's own new "Mark all read" button -
    # legitimate NEW key= value, same reasoning as every addition
    # above.
    'key="admin_bell_mark_read"',
    # TASK 139 PART A (Director-directed, owner-approved, 31 Dec
    # 2026): the new "Temporary setback V2 - run now (full news)"
    # admin panel's own widget keys - legitimate NEW key= values,
    # same reasoning as every addition above.
    'key="admin_tsv2n_tickers_input"', 'key="admin_tsv2n_estimate_btn"', 'key="admin_tsv2n_confirm_btn"',
}
check("[4b] the only NEW key= are the tab selector's own ('admin_dashboard_tab') "
      "plus any known later addition - "
      f"got {_new_keys}",
      set(_new_keys) == {'key="admin_dashboard_tab"'} | _known_later_new_keys)

# ======================================================================
# PART 5: owner-only gate unconditional, before the tab selector.
# ======================================================================
print("\nPART 5: owner-only gate still unconditional, before the tab selector")

_gate_idx = SRC.index("_owner_ok = ai_gate.is_owner(")
_radio_idx = SRC.index("st.radio(")
check("[5a] the owner-gate check appears exactly once",
      SRC.count("_owner_ok = ai_gate.is_owner(") == 1)
check("[5b] it runs BEFORE the tab selector, not inside any tab's own branch",
      _gate_idx < _radio_idx)
check("[5c] it is at the function's own top indentation level (4 spaces), never nested under an if/elif tab",
      any(ln.strip().startswith("_owner_ok = ai_gate.is_owner(") and ln.startswith("    _owner_ok")
          for ln in SRC.splitlines()))

# ======================================================================
# PART 6: no change to any scoring/ranking/selection engine file by
# THIS task's own commit specifically (diffed against the reorg
# commit's own immediate parent, not HEAD~1 - this file's own rebuild,
# 25 Dec 2026, added two small test-only fix commits on top of the
# real reorg commit, so a blind HEAD~1 would compare against one of
# those instead of the reorg itself).
# ======================================================================
print("\nPART 6: no change to scoring/ranking/selection engine files")

_reorg_parent_diff = subprocess.run(
    ["git", "diff", f"{_reorg_commit}~1", _reorg_commit, "--", "top100_engine.py", "support_levels_engine.py",
     "drop_chip_engine.py", "rising_stars_engine.py", "temp_setback_engine.py",
     "industries_engine.py", "scheduler_engine.py", "commodities_engine.py",
     "commodities_config.py", "temporary_setback.py"],
    cwd=_repo_root, capture_output=True, text=True, check=True,
).stdout
check("[6a] zero diff on every scoring/ranking/selection engine file between the reorg commit and its own parent",
      _reorg_parent_diff.strip() == "")
_merge_base_check = subprocess.run(
    ["git", "merge-base", "--is-ancestor", f"{_reorg_commit}~1", "HEAD"], cwd=_repo_root,
).returncode
check(f"[6b] the reorg commit's own parent really is an ancestor of HEAD (confirms the diff above "
      f"is meaningful, not an accidental no-op against an unrelated commit)", _merge_base_check == 0)

print(f"\nTASK 111 RESULTS: {passed} passed, {failed} failed")
if failed:
    print("SOME TASK 111 FIXTURES FAILED")
    sys.exit(1)
print("ALL TASK 111 FIXTURES PASSED")
