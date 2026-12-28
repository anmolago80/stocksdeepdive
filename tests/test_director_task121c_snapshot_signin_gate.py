"""
TASK 121C (Director-directed, owner-approved, 28 Dec 2026) - every
/s/<ticker> snapshot page gated behind sign-in: a signed-out visitor
is redirected to /deep-dive?ticker=<ticker> (which already shows its
own real inline sign-in prompt for this exact ticker, via app.py's
pre-existing _signin_wall_blocked("deep_dive", ticker)/_render_
signin_wall_prompt() - the SAME gate the rest of the site and
/api/v1/* already use, reused here via server.py's own existing
signin_wall.wall_live() + _signed_in_email() helpers, same pattern as
universe_snapshot_page()/research_snapshot_page()'s own established
gates). Signed-in visitors and the owner (who is simply a signed-in
visitor once actually signed in, same reasoning as those two sibling
gates) see exactly what they saw before - zero change to that code
path. No exemptions: no crawler/bot/IP allowlist, and (a deliberate,
flagged judgment call, unlike the two sibling routes) no share-token
bypass either, since this route never had one and the Director's own
spec says "no exemptions" with no mention of one.

Run: python3 tests/test_director_task121c_snapshot_signin_gate.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task121c_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL
os.environ.pop("SIGNIN_WALL_LIVE", None)
os.environ["INDEXABLE_PAGES"] = "all"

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


import server
import snapshot_store
import email_auth
import signin_wall


class _FakeRequest:
    def __init__(self, path, cookies=None, query=None):
        self.headers = {}
        self.cookies = cookies or {}
        self.query_params = query or {}

        class url:
            scheme = "https"
        url.path = path
        self.url = url


snapshot_store.save_snapshot(
    "T121C", "S&P 500",
    {"Ticker": "T121C", "Quality": 83, "Value": 71, "Price": 123.45, "Moat": "Wide"},
)

_ticker = "T121C"


print("PART A: wall OFF (default) - unchanged, full data regardless of sign-in state")

os.environ.pop("SIGNIN_WALL_LIVE", None)
_resp_wall_off = server.snapshot_page(_ticker, _FakeRequest(f"/s/{_ticker}"))
_html_wall_off = _resp_wall_off.body.decode()
check("A1: wall OFF, signed out - 200, not a redirect",
      getattr(_resp_wall_off, "status_code", 200) != 302)
check("A2: wall OFF, signed out - the real snapshot HTML renders (ticker present)",
      _ticker in _html_wall_off)
check("A3: wall OFF - cache header stays 'public, max-age=1800' (genuinely "
      "public content, unchanged)",
      _resp_wall_off.headers.get("cache-control") == "public, max-age=1800")


print()
print("PART B: wall ON, signed OUT - redirected to /deep-dive?ticker=<ticker>, "
      "never the data, never an error")

os.environ["SIGNIN_WALL_LIVE"] = "1"
_resp_blocked = server.snapshot_page(_ticker, _FakeRequest(f"/s/{_ticker}"))
check("B1: wall ON, signed out - 302 redirect (never a 404/error)",
      getattr(_resp_blocked, "status_code", 200) == 302)
check("B2: redirects to /deep-dive?ticker=<ticker> (the page that already "
      "shows the real sign-in prompt for this exact ticker)",
      _resp_blocked.headers.get("location") == f"/deep-dive?ticker={_ticker}")
_body_blocked = (_resp_blocked.body or b"").decode()
check("B3: the redirect response body carries no price/score/financial numbers "
      "(no snapshot data leaked in the redirect itself)",
      "83" not in _body_blocked and "123.45" not in _body_blocked and "Wide" not in _body_blocked)

_resp_blocked_es = server.snapshot_page(_ticker, _FakeRequest(f"/es/s/{_ticker}"))
check("B4: Spanish route (/es/s/<ticker>) redirects with &lang=es appended",
      _resp_blocked_es.headers.get("location") == f"/deep-dive?ticker={_ticker}&lang=es")

_resp_share = server.snapshot_page(
    _ticker, _FakeRequest(f"/s/{_ticker}", query={"share": "anything-at-all"}))
check("B5: a ?share= query param does NOT bypass the gate (deliberate - this "
      "route never had a share-token exemption before, per the Director's "
      "own 'no exemptions' wording; flagged in the report)",
      getattr(_resp_share, "status_code", 200) == 302)


print()
print("PART C: wall ON, signed IN (via the sdd_auth cookie) - identical to "
      "wall-OFF behaviour, byte for byte")

_tok = email_auth.create_session("task121c-test@example.com")
_resp_signed_in = server.snapshot_page(
    _ticker, _FakeRequest(f"/s/{_ticker}", cookies={"sdd_auth": _tok}))
check("C1: wall ON, signed in - 200, NOT a redirect",
      getattr(_resp_signed_in, "status_code", 200) != 302)
_html_signed_in = _resp_signed_in.body.decode()
check("C2: wall ON, signed in - the exact same HTML as wall-OFF (page is "
      "identical to before, per the Director's own test requirement)",
      _html_signed_in == _html_wall_off)
check("C3 (Director fix, 28 Dec 2026): wall ON, signed in - cache header is "
      "'private, no-store', NOT 'public' (a shared/CDN cache must never "
      "hand this personalized-by-gate-status render to a signed-out "
      "visitor later)",
      _resp_signed_in.headers.get("cache-control") == "private, no-store")

_resp_blocked_cache = server.snapshot_page(_ticker, _FakeRequest(f"/s/{_ticker}"))
check("C4: wall ON, signed out - the redirect itself carries no caching "
      "promise either (RedirectResponse sets no Cache-Control at all by "
      "default, so nothing here can be shared-cached as a stand-in for "
      "the gated content)",
      _resp_blocked_cache.headers.get("cache-control") is None)


print()
print("PART D: an unknown ticker still 404s regardless of sign-in state - "
      "the pre-existing not-found check runs BEFORE this task's own gate")

_resp_unknown = server.snapshot_page("ZZZNOPE", _FakeRequest("/s/ZZZNOPE"))
check("D1: wall ON, signed out, unknown ticker - still a plain 404, not a "
      "redirect (not-found is checked first)",
      getattr(_resp_unknown, "status_code", 200) == 404)


print()
print("PART E: default-off sanity, once more, end to end")

os.environ.pop("SIGNIN_WALL_LIVE", None)
check("E1: SIGNIN_WALL_LIVE unset at the very end -> wall_live() False",
      signin_wall.wall_live() is False)
_resp_final = server.snapshot_page(_ticker, _FakeRequest(f"/s/{_ticker}"))
check("E2: wall unset, signed out - full data again, no lingering redirect state",
      getattr(_resp_final, "status_code", 200) != 302)


print()
print("PART F: /s/ (snapshot_index) - owner decision (28 Dec 2026): gated "
      "the same way as /s/<ticker>")

os.environ.pop("SIGNIN_WALL_LIVE", None)
_idx_off = server.snapshot_index(_FakeRequest("/s/"))
check("F1: wall OFF - /s/ serves the full list (200, not a redirect)",
      getattr(_idx_off, "status_code", 200) != 302)
_idx_html_off = _idx_off.body.decode()
check("F2: wall OFF - cache header stays 'public, max-age=900' (unchanged)",
      _idx_off.headers.get("cache-control") == "public, max-age=900")

os.environ["SIGNIN_WALL_LIVE"] = "1"
_idx_blocked = server.snapshot_index(_FakeRequest("/s/"))
check("F3: wall ON, signed out - /s/ REDIRECTS (never an error)",
      getattr(_idx_blocked, "status_code", 200) == 302)
check("F4: redirects to /scanner (nearest existing many-tickers view "
      "that already has its own real sign-in prompt)",
      _idx_blocked.headers.get("location") == "/scanner")

_idx_blocked_es = server.snapshot_index(_FakeRequest("/es/s/"))
check("F5: /es/s/ redirects to /es/scanner",
      _idx_blocked_es.headers.get("location") == "/es/scanner")

_tok2 = email_auth.create_session("task121c-test2@example.com")
_idx_signed_in = server.snapshot_index(_FakeRequest("/s/", cookies={"sdd_auth": _tok2}))
check("F6: wall ON, signed in - 200, NOT a redirect",
      getattr(_idx_signed_in, "status_code", 200) != 302)
check("F7: wall ON, signed in - byte-identical to wall-OFF output",
      _idx_signed_in.body.decode() == _idx_html_off)
check("F8 (Director fix, 28 Dec 2026): wall ON, signed in - cache header "
      "is 'private, no-store', never shared-cacheable",
      _idx_signed_in.headers.get("cache-control") == "private, no-store")

os.environ.pop("SIGNIN_WALL_LIVE", None)
print("[part_f_snapshot_index_gate] OK")


print()
print("=" * 70)
print(f"TASK 121C RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
