"""
TASK 121C Director fix (28 Dec 2026), gap 2: _og_read_or_render()
serves "today's cached PNG" from og_cache/ by filename. A card
rendered EARLIER THE SAME UTC DAY (with the numbers TASK 121C just
stripped) would otherwise keep being served straight through this
exact deploy, until the UTC day rolls over - plus another 12h on top
from _OG_CACHE_HEADERS at any browser/CDN that already fetched it.

Fix: the cache KEY for ticker/research cards now carries a
_OG_CARD_VERSION_PREFIX ("v2-") prefix - a pre-fix file is simply
un-findable under its new name (a cache MISS, not a stale HIT), and
_og_cleanup_prefix_version_cache() (called once at every startup,
harmless to repeat) removes any leftover pre-fix ticker/research file
from disk. The default/blog cards are untouched - neither carries
per-ticker numbers.

Run: python3 tests/test_director_task121c_og_cache_versioning.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task121c_og_cache_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL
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

_TICKER = "OGV2"
snapshot_store.save_snapshot(
    _TICKER, "S&P 500",
    {"Ticker": _TICKER, "Quality": 83, "Value": 71, "Price": 123.45, "Moat": "Wide"},
)

_OLD_FAKE_BYTES = b"OLD-UNVERSIONED-FAKE-PNG-WITH-NUMBERS-123.45"


def _write_old_style_cache_file():
    """Pre-seeds the OLD (pre-fix, unversioned) cache path with today's
    mtime - exactly what a card rendered earlier the same UTC day,
    before this deploy, would have left behind."""
    old_path = server._og_cache_path(_TICKER)
    with open(old_path, "wb") as f:
        f.write(_OLD_FAKE_BYTES)
    return old_path


print("PART A: a pre-existing same-day cached PNG under the OLD name "
      "is NOT served; the request renders fresh under the NEW name")

_old_path = _write_old_style_cache_file()
check("A1: the old-style file genuinely exists before the request "
      "(sanity check on the test's own setup)",
      os.path.exists(_old_path))

_resp = server.og_ticker_card(_TICKER)
_body = _resp.body
check("A2: the response is NOT the old fake bytes - the old cache file "
      "under the unversioned name is never read at all any more",
      _body != _OLD_FAKE_BYTES)
check("A3: the response is a real, freshly-rendered PNG (starts with "
      "the PNG magic bytes, not the fake placeholder text)",
      _body[:8] == b"\x89PNG\r\n\x1a\n")

_new_path = server._og_cache_path(f"{server._OG_CARD_VERSION_PREFIX}{_TICKER}")
check("A4: a NEW cache file now exists under the versioned name",
      os.path.exists(_new_path))
check("A5: the new cache file's own contents match what was served "
      "this request (the fresh render was actually cached, not just "
      "returned uncached)",
      open(_new_path, "rb").read() == _body)
check("A6: the OLD unversioned file is untouched by the request itself "
      "(still sitting there with its own fake bytes - the REQUEST path "
      "doesn't delete it; only the startup cleanup below does)",
      os.path.exists(_old_path) and open(_old_path, "rb").read() == _OLD_FAKE_BYTES)


print()
print("PART B: the new card is genuinely the stripped (no-numbers) card")

import og_card_render as ogr

_expected = ogr.render_ticker_card(
    _TICKER,
    snapshot_store.public_view(snapshot_store.get_snapshot(_TICKER).get("data") or {}),
    snapshot_store.get_snapshot(_TICKER).get("generated_at"),
    moat=snapshot_store.get_snapshot(_TICKER).get("moat"),
)
check("B1: the served card is byte-identical to a direct call of the "
      "(already Director-verified) stripped render_ticker_card()",
      _body == _expected)


print()
print("PART C: _og_cleanup_prefix_version_cache() - the startup sweep")

_default_path = server._og_cache_path("_default")
with open(_default_path, "wb") as f:
    f.write(b"FAKE-DEFAULT-CARD-UNTOUCHED")
_blog_path = server._og_cache_path("blog__some-post")
with open(_blog_path, "wb") as f:
    f.write(b"FAKE-BLOG-CARD-UNTOUCHED")
_v2_path = server._og_cache_path(f"{server._OG_CARD_VERSION_PREFIX}ALREADY-FIXED")
with open(_v2_path, "wb") as f:
    f.write(b"FAKE-ALREADY-VERSIONED-CARD")

server._og_cleanup_prefix_version_cache()

check("C1: the OLD unversioned ticker file IS removed by the cleanup",
      not os.path.exists(_old_path))
check("C2: the default card file is left alone",
      os.path.exists(_default_path) and open(_default_path, "rb").read() == b"FAKE-DEFAULT-CARD-UNTOUCHED")
check("C3: the blog card file is left alone",
      os.path.exists(_blog_path) and open(_blog_path, "rb").read() == b"FAKE-BLOG-CARD-UNTOUCHED")
check("C4: an already-versioned (v2-) file is left alone",
      os.path.exists(_v2_path) and open(_v2_path, "rb").read() == b"FAKE-ALREADY-VERSIONED-CARD")
check("C5: the new v2- ticker card rendered in Part A is STILL there "
      "after the cleanup (the cleanup never removes anything this fix "
      "itself writes)",
      os.path.exists(_new_path))

server._og_cleanup_prefix_version_cache()
check("C6: running the cleanup a SECOND time is a harmless no-op - "
      "nothing left to remove, no exception, every file above "
      "untouched",
      os.path.exists(_default_path) and os.path.exists(_blog_path)
      and os.path.exists(_v2_path) and os.path.exists(_new_path))


print()
print("PART D: research card - same versioning, via the real route")

import share_link_store
from unittest import mock

_RESEARCH_TICKER = "OGRV2"


def _fake_ctx(ticker):
    return {"covered": True, "company_name": "Research Co", "fair_value": 42.0,
            "generated_at": "2026-12-01T00:00:00Z", "token": "tok123"}


with mock.patch.object(server, "_research_card_context", side_effect=_fake_ctx):
    _old_research_path = server._og_cache_path(f"research__{_RESEARCH_TICKER}__tok123")
    with open(_old_research_path, "wb") as f:
        f.write(b"OLD-RESEARCH-CARD-WITH-FAIR-VALUE-42")

    _resp_research = server.og_research_ticker_card_versioned(_RESEARCH_TICKER, "tok123")
    _research_body = _resp_research.body
    check("D1: the research card response is NOT the old fake bytes",
          _research_body != b"OLD-RESEARCH-CARD-WITH-FAIR-VALUE-42")
    check("D2: the research card response is a real PNG",
          _research_body[:8] == b"\x89PNG\r\n\x1a\n")

    _new_research_path = server._og_cache_path(
        f"{server._OG_CARD_VERSION_PREFIX}research__{_RESEARCH_TICKER}__tok123")
    check("D3: a NEW cache file exists under the versioned research name",
          os.path.exists(_new_research_path))
    check("D4: the old unversioned research file is untouched by the request",
          os.path.exists(_old_research_path))


print()
print("=" * 70)
print(f"TASK 121C OG CACHE VERSIONING RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
