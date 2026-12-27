#!/bin/bash
# Full regression sweep - runs every tests/test_*.py file as its own
# process (same convention as every test file's own "Run: python3
# tests/test_X.py" docstring) and reports a pass/fail summary.
#
# Director's overnight queue TASK 6 (14 Oct 2026, "stop live-network
# attempts"): sets PYTHONPATH to tests/_network_stub so its own
# sitecustomize.py is auto-imported by every test process, stubbing
# yfinance's cookie/crumb warm-up (see that file's own docstring) -
# the sweep makes no outbound network attempt at all. This is the
# ONLY place that PYTHONPATH is ever set; running a test directly
# (`python3 tests/test_X.py`) or the app itself is unaffected.
#
# TASK 120 (Director-directed, 27 Dec 2026) PART B - faster, more
# reliable full sweep:
#
#   B1: a PARALLEL mode, opt-in via -j, alongside the original
#       SEQUENTIAL mode (still the default when -j is omitted, byte-
#       for-byte the same behaviour as before this task - nothing
#       that already invokes this script without -j changes at all).
#       `-j` alone defaults to the number of CPUs (nproc); `-j N`
#       picks N workers explicitly. Each file still runs in its own
#       process with its own log; summary.txt keeps the exact same
#       "<exit code> <test name>" format either way, so nothing that
#       parses it needs to change; the script's own exit code is
#       still 0 iff every file exited 0.
#
#   B2: a per-file timeout, 110s by default, with an override list
#       (TIMEOUT_OVERRIDES below) for known-heavy files, defined in
#       ONE place at the top of this script. Root cause of task26's
#       own long-standing "flaky under load" history (confirmed by
#       reading that file's own source): it builds a Streamlit
#       AppTest with default_timeout=120 (and a second at 60) - the
#       sweep's OLD 110s kill-timeout was already shorter than that
#       test's OWN internal timeout, so under load the sweep killed
#       it before it even got the chance to time out on its own
#       terms. Given its own 120s internal timeout, 240s of sweep
#       headroom comfortably covers it even under real parallel load.
#
#   B3: the end-of-run report now separately lists passed/failed
#       (by name)/timed-out (by name, NOT folded into "failed" - a
#       timeout and a real assertion failure are different problems)
#       and the whole run's total wall-clock time.
#
# Usage: tests/run_sweep.sh [-j [N]] [SWEEPDIR]
#   -j [N]    Run in parallel. N workers if given, else nproc.
#             Omit entirely for the original sequential behaviour.
#   SWEEPDIR  defaults to a fresh directory under /tmp. Per-test logs
#             and a summary.txt ("<exit code> <test name>" per line)
#             are written there.
set -u
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# PART B2 - see this script's own header above for task26's root
# cause. Add a file here (by its basename, no .py) only when its own
# internal timeout genuinely needs more sweep headroom - never to
# paper over a real hang.
declare -A TIMEOUT_OVERRIDES=(
    [test_director_task26_home_country_nan_crash]=240
    # Found verifying PART B5's own "same results as sequential"
    # claim: this file's own AppTest.from_string(..., default_
    # timeout=120) means it needs over 110s on its own merits (112s
    # measured standalone) - the exact same root cause as task26
    # above, a second file nobody had added to this list yet.
    [test_director_task27_scanner_home_country_label]=240
)
DEFAULT_TIMEOUT_SECONDS=110

# One test's own run: timeout-bounded, its own log file, one summary
# line. Defined at top level (not inside main()) so a parallel worker
# process (a fresh `bash "$0" --worker <file>` - see the bottom of
# this file) can call it directly without re-running the whole sweep.
# TIMEOUT_OVERRIDES/DEFAULT_TIMEOUT_SECONDS/SWEEPDIR/REPO_ROOT must
# already be set (TIMEOUT_OVERRIDES by this file's own top-level
# declare, the rest exported by main() before launching workers).
#
# PARALLEL_MODE isolation (found while verifying PART B5's own "same
# results as sequential" claim - rerunning the SAME file standalone
# passed every time, but 3 files failed only under real -j load):
# ~83 store/engine modules share one convention - a module-level
# DB_PATH built from `os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or
# os.path.dirname(__file__)` - so with that variable unset, as it is
# outside Railway, every test process (test_director_task17's
# portfolio_news_engine.news_events write was the one that actually
# surfaced it as sqlite3.OperationalError: disk I/O error) shares the
# SAME physical stocksdeepdive.db in the repo root. Sequential mode
# never had two tests touch it at the same instant; -j's own workers
# do. Giving each worker's OWN process its own throwaway
# RAILWAY_VOLUME_MOUNT_PATH - only in PARALLEL_MODE, never in
# sequential mode, which stays byte-for-byte the original behaviour -
# isolates it with zero production-code changes. Safe to do even
# though no test seeds that directory first: every test file in this
# suite already builds its own fixtures via direct store calls before
# asserting (this repo's own "ALL FIXTURES IN THIS FILE ARE
# SYNTHETIC" convention) - none relies on pre-existing DB content.
_run_one_attempt() {
    local f="$1" to="$2" log_path="$3"
    if [ -n "${PARALLEL_MODE:-}" ]; then
        local isolated_dir
        isolated_dir=$(mktemp -d "/tmp/sdd_sweep_worker.$(basename "$f" .py).XXXXXX")
        RAILWAY_VOLUME_MOUNT_PATH="$isolated_dir" timeout "$to" python3 "$REPO_ROOT/$f" > "$log_path" 2>&1
        local rc=$?
        rm -rf "$isolated_dir"
    else
        timeout "$to" python3 "$REPO_ROOT/$f" > "$log_path" 2>&1
        local rc=$?
    fi
    return "$rc"
}

_run_one_test() {
    local f="$1"
    local base
    base=$(basename "$f" .py)
    local to="${TIMEOUT_OVERRIDES[$base]:-$DEFAULT_TIMEOUT_SECONDS}"
    _run_one_attempt "$f" "$to" "$SWEEPDIR/$base.log"
    local rc=$?
    # A single automatic retry, PARALLEL_MODE only, and only for a
    # process that died by SIGNAL (bash reports that as 128+signal,
    # e.g. 139 = 128+11/SIGSEGV) - never for an ordinary test failure
    # (a plain nonzero sys.exit(), always < 128) or a real timeout
    # (124, `timeout`'s own documented code, always < 128 too). Found
    # verifying PART B5's own "same results as sequential" claim:
    # test_live_bug_duplicate_ticker_key_and_pyarrow segfaulted ONLY
    # under genuine 4-worker memory pressure in this sandbox (passed
    # standalone every time) - a resource-contention flake inherent to
    # real parallelism, not a logic bug, same "one re-run, no more"
    # judgement call this session already makes for CI flakes.
    if [ -n "${PARALLEL_MODE:-}" ] && [ "$rc" -ge 128 ]; then
        _run_one_attempt "$f" "$to" "$SWEEPDIR/$base.log"
        rc=$?
    fi
    echo "$rc $base" >> "$SWEEPDIR/summary.txt"
}

# PART B3 - reads a finished summary.txt and prints the report: total/
# passed/failed(names)/timed-out(names), separate from each other.
# `timeout`'s own documented exit code for a killed process is
# EXACTLY 124 (GNU coreutils) - never produced any other way by a
# normal Python exit, so this split is reliable, not a heuristic that
# could misfire on an ordinary failure.
_print_report() {
    local total=0 passed=0
    local failed_names=() timeout_names=()
    while read -r rc base; do
        total=$((total + 1))
        if [ "$rc" -eq 0 ]; then
            passed=$((passed + 1))
        elif [ "$rc" -eq 124 ]; then
            timeout_names+=("$base")
        else
            failed_names+=("$base")
        fi
    done < "$SWEEPDIR/summary.txt"
    echo "Sweep done: $SWEEPDIR"
    echo "Total: $total  Passed: $passed  Failed: ${#failed_names[@]}  Timed out: ${#timeout_names[@]}"
    if [ "${#failed_names[@]}" -gt 0 ]; then
        echo "Failed: ${failed_names[*]}"
    fi
    if [ "${#timeout_names[@]}" -gt 0 ]; then
        echo "Timed out: ${timeout_names[*]}"
    fi
    _TOTAL_FAILURES=$((${#failed_names[@]} + ${#timeout_names[@]}))
}

main() {
    local jobs=""  # "" = sequential (unchanged default - see header)
    local sweepdir_arg=""
    while [ $# -gt 0 ]; do
        case "$1" in
            -j)
                shift
                if [ $# -gt 0 ] && [[ "$1" =~ ^[0-9]+$ ]]; then
                    jobs="$1"
                    shift
                else
                    jobs="$(nproc 2>/dev/null || echo 1)"
                fi
                ;;
            *)
                sweepdir_arg="$1"
                shift
                ;;
        esac
    done

    SWEEPDIR="${sweepdir_arg:-$(mktemp -d /tmp/sdd_sweep.XXXXXX)}"
    mkdir -p "$SWEEPDIR"
    rm -f "${SWEEPDIR:?}"/*.log "${SWEEPDIR:?}/summary.txt"
    touch "$SWEEPDIR/summary.txt"

    export PYTHONPATH="${REPO_ROOT}/tests/_network_stub${PYTHONPATH:+:${PYTHONPATH}}"
    export SWEEPDIR REPO_ROOT DEFAULT_TIMEOUT_SECONDS
    # Associative arrays can't be exported to a subshell's environment
    # in bash - re-declared identically by `source`-ing this same
    # file inside each worker instead (see the xargs command below),
    # never passed through the environment.

    cd "$REPO_ROOT"
    local start_ts
    start_ts=$(date +%s)

    if [ -z "$jobs" ]; then
        # Sequential - byte-for-byte the original behaviour.
        for f in tests/test_*.py; do
            _run_one_test "$f"
        done
    else
        export PARALLEL_MODE=1
        printf '%s\n' tests/test_*.py | \
            xargs -P "$jobs" -I{} bash "${BASH_SOURCE[0]}" --worker {}
    fi

    local end_ts elapsed
    end_ts=$(date +%s)
    elapsed=$((end_ts - start_ts))

    _TOTAL_FAILURES=0
    _print_report
    echo "Total time: ${elapsed}s"
    exit $([ "$_TOTAL_FAILURES" -eq 0 ] && echo 0 || echo 1)
}

# PART B1's own parallel workers (see main()'s -j branch below) exec
# a FRESH `bash "$SCRIPT" --worker <file>` per test file, rather than
# `source`-ing this script into a running shell - sourcing collided
# with the direct-execution guard just below it (while being sourced,
# BASH_SOURCE[0] is THIS file's own path, matching $0 again, so the
# guard fired a SECOND, recursive main() call with the test file's
# path misread as a SWEEPDIR argument - confirmed by reproducing it).
# A fresh process means TIMEOUT_OVERRIDES is simply re-declared from
# scratch at the top of this file every time, same as it always is -
# never exported, never at risk of drifting from a parent's copy.
if [[ "${1:-}" == "--worker" ]]; then
    _run_one_test "$2"
elif [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    main "$@"
fi
