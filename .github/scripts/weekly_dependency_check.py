#!/usr/bin/env python3
"""
.github/scripts/weekly_dependency_check.py

TASK 121B PART B2 (Director-directed, urgent, 27 Dec 2026) - run by
.github/workflows/weekly-dependency-check.yml on a GitHub-hosted
runner, never on the live server itself (a GitHub runner has pip's
own full PyPI network access this server's own outbound network
policy may not, and this keeps the live site from ever shelling out
to pip on its own). Checks every package pinned in requirements.txt
(TASK 121B PART B1's own exact-version freeze) against PyPI's latest
release, reports the result to the live server's own /admin/deps-
check-report endpoint (HMAC-style ADMIN_REFRESH_KEY auth, the SAME
shared secret as server.py's own _admin_preview_ok()/this task's own
_deps_check_auth_ok() - stored as this repo's own ADMIN_REFRESH_KEY
GitHub Actions secret, which the OWNER must add once in GitHub's own
repo settings to match the live Railway env var of the same name -
this script cannot set that secret itself), and prints a GitHub-
Actions-readable summary the workflow's own next step uses to decide
whether to open/update a tracking issue.

Every function below except main() is a pure function (or isolated to
one subprocess/network call) so the real decision logic is unit-
testable without a real pip/PyPI/HTTP round trip - see
tests/test_director_task121b_weekly_dependency_check.py.
"""
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

REQUIREMENTS_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "requirements.txt")


def pinned_packages(requirements_text):
    """{package_name (lowercase): pinned_version} from requirements.txt's
    own `package==X.Y.Z` lines - comments and blank lines skipped,
    extras (e.g. uvicorn[standard]) stripped to the bare package name
    so the lookup key matches what `pip index versions` expects."""
    pinned = {}
    for line in requirements_text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or "==" not in line:
            continue
        name, version = line.split("==", 1)
        name = name.split("[", 1)[0].strip()
        if name:
            pinned[name.lower()] = version.strip()
    return pinned


def latest_version_from_pip_index_output(stdout):
    """Parses `pip index versions <pkg>`'s own stdout - returns the
    latest available version string, or None if the expected
    "Available versions: X, Y, Z" line isn't present (an unexpected
    output shape, treated as "couldn't determine latest" rather than
    guessed from a different line)."""
    match = re.search(r"Available versions:\s*([^\n]+)", stdout)
    if not match:
        return None
    first = match.group(1).split(",")[0].strip()
    return first or None


def check_one_package(name, timeout=30, runner=subprocess.run):
    """(latest_version_or_None, error_message_or_None) for one
    package - `runner` is swappable for a test double, never calls
    pip directly in a test. A pip exit-code failure or a timeout is
    reported as an error for THIS package only, never raised - one
    package's own index lookup failing must never abort the whole
    weekly check for every other package."""
    try:
        result = runner(["pip", "index", "versions", name],
                         capture_output=True, text=True, timeout=timeout)
    except Exception as e:
        return None, str(e)
    if result.returncode != 0:
        return None, (result.stderr or "").strip()[:200]
    return latest_version_from_pip_index_output(result.stdout), None


def build_check_result(pinned, lookup_fn):
    """Pure aggregation: given {package: pinned_version} and a
    lookup_fn(name) -> (latest_or_None, error_or_None) for one
    package (the real check_one_package(), or a test double), returns
    {"ok", "outdated", "error_message"} - the EXACT shape server.py's
    own /admin/deps-check-report endpoint expects.

    ok=False only when EVERY package's own lookup failed (a systemic
    problem - e.g. PyPI itself unreachable from the runner) - a
    handful of individual lookup failures among many successes is
    folded into `outdated`'s own absence for those packages, not
    treated as the whole check having failed (same "don't let one bad
    ticker take down a whole batch" shape as this codebase's own
    other parallel-fetch jobs)."""
    outdated = []
    errors = []
    for name in sorted(pinned):
        current = pinned[name]
        latest, error = lookup_fn(name)
        if error:
            errors.append(f"{name}: {error}")
            continue
        if latest and latest != current:
            outdated.append({"package": name, "current": current, "latest": latest})
    if pinned and len(errors) == len(pinned):
        return {"ok": False, "outdated": [], "error_message": "; ".join(errors[:5])}
    return {"ok": True, "outdated": outdated, "error_message": None}


def report_to_server(server_url, admin_key, result, timeout=30):
    """POSTs `result` (the build_check_result() dict) to server_url +
    "/admin/deps-check-report", X-Admin-Key: admin_key. Returns True
    on a 2xx response, False otherwise (never raises - a reporting
    failure is logged by the caller, never crashes the workflow step
    that still needs to decide whether to file a GitHub issue)."""
    req = urllib.request.Request(
        server_url.rstrip("/") + "/admin/deps-check-report",
        data=json.dumps(result).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Admin-Key": admin_key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except urllib.error.HTTPError as e:
        print(f"[weekly_dependency_check] report POST failed: HTTP {e.code}", file=sys.stderr)
        return False
    except Exception as e:
        print(f"[weekly_dependency_check] report POST failed: {e}", file=sys.stderr)
        return False


def needs_github_issue(result):
    """True iff the workflow's own next step should open/update a
    tracking issue - the check itself failed, OR it ran fine but found
    at least one outdated package. Never true for "ok, nothing
    outdated" (the common case every other week)."""
    return (not result["ok"]) or bool(result["outdated"])


def issue_body(result):
    if not result["ok"]:
        return (f"The weekly dependency check itself failed:\n\n"
                f"```\n{result['error_message']}\n```\n\n"
                f"No package versions could be compared this week.")
    lines = ["The weekly dependency check found package(s) with a newer version "
             "available than the one pinned in `requirements.txt`:", ""]
    for row in result["outdated"]:
        lines.append(f"- `{row['package']}`: {row['current']} -> {row['latest']}")
    lines.append("")
    lines.append("Review each one and bump the pin in `requirements.txt` deliberately "
                  "(TASK 121B PART B1's own freeze - never auto-bumped).")
    return "\n".join(lines)


def main():
    server_url = os.environ.get("DEPS_CHECK_SERVER_URL", "https://stocksdeepdive.com")
    admin_key = os.environ.get("ADMIN_REFRESH_KEY", "")
    with open(REQUIREMENTS_PATH) as f:
        pinned = pinned_packages(f.read())
    result = build_check_result(pinned, check_one_package)
    print(f"[weekly_dependency_check] ok={result['ok']} "
          f"outdated={len(result['outdated'])} error={result['error_message']!r}")
    if admin_key:
        report_to_server(server_url, admin_key, result)
    else:
        print("[weekly_dependency_check] ADMIN_REFRESH_KEY not set - skipping server report",
              file=sys.stderr)
    # GITHUB_OUTPUT: the workflow's own next step reads these to decide
    # whether to open/update the tracking issue, without re-running the
    # check or re-parsing this script's own stdout.
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a") as f:
            f.write(f"needs_issue={'true' if needs_github_issue(result) else 'false'}\n")
            f.write(f"issue_title={json.dumps('Weekly dependency check')}\n")
    with open("deps_check_issue_body.md", "w") as f:
        f.write(issue_body(result) if needs_github_issue(result) else "")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
