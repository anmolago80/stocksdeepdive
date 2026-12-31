"""
TASK 137 (Director-directed, owner-approved, 31 Dec 2026).

PART A - 10% holder flag misread (confirmed live on SEC): insider_
engine._parse_form4()'s own _flag() helper only ever matched the
literal text "1" for isDirector/isOfficer/isTenPercentOwner - newer
SEC filings (e.g. BLKB filing 0000905148-26-005194, Clearlake
Capital, isTenPercentOwner=true, sold 8,000,000 shares ~$414m) write
"true"/"false" instead, so every one of those silently stayed False.
A1: _flag() now accepts "1" or "true" (case-insensitive, whitespace-
stripped) for all three flags. A2: a one-off, guarded reset of every
SEC row currently stored as False/0 back to NULL, so the existing
backfill machinery (run_full_backfill_ten_percent_owner_flags()) re-
parses them with the fixed parser - triggered once by the existing
deploy-time backfill thread (scheduler_engine.start()).

PART B - the VALE headline that renders one letter per line in the
Admin "C6. Headline relevance check" panel. A full source-level audit
of the live fetch/filter pipeline (every _fetch_* function in
portfolio_news_engine.py, _normalize_headline_title(), relevant_
headlines(), _is_relevant(), _distinctive_name_tokens(), and the C6
panel's own code in app.py) found no code path that iterates a title
STRING character-by-character into a list/set - every fetcher always
returns [] or a list of well-formed {"title": ..., "source": ...}
dicts, and the normalizer only ever strips Unicode Cf-category
characters/collapses whitespace, never splits a string into its own
characters. This sandbox has no outbound network access to Google
News/NewsAPI/GDELT/Yahoo Finance (confirmed earlier this session for
sec.gov), so the live bug could not be reproduced here. Per the
Director's own B4 fallback ("if not [found from the source], report
the raw repr... so the Director can root-cause it"), B1-B3 build the
instrumentation (st.text/st.code rendering, a collapsed "Raw titles"
repr() section, and uncapped per-run repr() logging for the 3 C6
tickers) so the NEXT real run - which only the Director, with live
network access, can trigger - captures the exact raw repr if the
symptom still reproduces.

All fixtures are synthetic (no outbound SEC/ASX/news network access in
this sandbox) - the BLKB-style Form 4 XML below is built directly from
the Director's own quoted live filing details (ticker, filer, relation-
ship flags, share count, price), same "best-effort realistic, not
independently confirmable here" standing caveat this session's other
synthetic-fixture test files already carry.

Run: python3 tests/test_director_task137_ten_percent_flag_and_vale_headline.py
"""
import inspect
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_TESTVOL = tempfile.mkdtemp(prefix="task137_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TESTVOL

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


import card_extras_engine  # noqa: E402
import insider_engine  # noqa: E402
import insider_store  # noqa: E402
import scheduler_engine  # noqa: E402


class _FakeResp:
    def __init__(self, content, status_code=200):
        self.content = content
        self.status_code = status_code
        self.headers = {}


def _form4_xml(is_director, is_officer, is_ten_pct, action="S", shares="8000000",
                price="51.77", owner_name="Clearlake Capital Group, L.P."):
    return f"""<?xml version="1.0"?>
<ownershipDocument>
  <issuer><issuerTradingSymbol>BLKB</issuerTradingSymbol></issuer>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>{owner_name}</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship>
      <isDirector>{is_director}</isDirector>
      <isOfficer>{is_officer}</isOfficer>
      <isTenPercentOwner>{is_ten_pct}</isTenPercentOwner>
    </reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <transactionCoding><transactionCode>{action}</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>{shares}</value></transactionShares>
        <transactionPricePerShare><value>{price}</value></transactionPricePerShare>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>""".encode("utf-8")


# --------------------------------------------------------------------------- #
# PART A1: _flag() case/value coverage
# --------------------------------------------------------------------------- #

print("PART A1: _flag() case/value coverage")

with mock.patch.object(insider_engine.requests, "get",
                        return_value=_FakeResp(_form4_xml("false", "false", "true"))):
    r = insider_engine._parse_form4("http://fake/a1-true")
check("[A1] lowercase 'true' -> is_ten_percent_owner=True", r["is_ten_percent_owner"] is True)
check("[A1] real BLKB-style fixture also parses action/quantity/price correctly",
      r["action"] == "SELL" and r["quantity"] == 8000000.0 and r["price"] == 51.77)

with mock.patch.object(insider_engine.requests, "get",
                        return_value=_FakeResp(_form4_xml("false", "false", "1"))):
    r = insider_engine._parse_form4("http://fake/a1-one")
check("[A1] literal '1' still -> True (pre-existing behavior preserved)", r["is_ten_percent_owner"] is True)

with mock.patch.object(insider_engine.requests, "get",
                        return_value=_FakeResp(_form4_xml("false", "false", "false"))):
    r = insider_engine._parse_form4("http://fake/a1-false")
check("[A1] 'false' -> False", r["is_ten_percent_owner"] is False)

with mock.patch.object(insider_engine.requests, "get",
                        return_value=_FakeResp(_form4_xml("false", "false", "0"))):
    r = insider_engine._parse_form4("http://fake/a1-zero")
check("[A1] literal '0' -> False", r["is_ten_percent_owner"] is False)

with mock.patch.object(insider_engine.requests, "get",
                        return_value=_FakeResp(_form4_xml("false", "false", "True"))):
    r = insider_engine._parse_form4("http://fake/a1-titlecase")
check("[A1] 'True' (title-case) -> True (case-insensitive)", r["is_ten_percent_owner"] is True)

with mock.patch.object(insider_engine.requests, "get",
                        return_value=_FakeResp(_form4_xml("false", "false", "  true  "))):
    r = insider_engine._parse_form4("http://fake/a1-padded")
check("[A1] whitespace-padded '  true  ' -> True (stripped)", r["is_ten_percent_owner"] is True)

_xml_missing_el = b"""<?xml version="1.0"?>
<ownershipDocument>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>Someone</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship>
      <isDirector>false</isDirector>
      <isOfficer>false</isOfficer>
    </reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable><nonDerivativeTransaction>
    <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
  </nonDerivativeTransaction></nonDerivativeTable>
</ownershipDocument>"""
with mock.patch.object(insider_engine.requests, "get", return_value=_FakeResp(_xml_missing_el)):
    r = insider_engine._parse_form4("http://fake/a1-missing")
check("[A1] isTenPercentOwner element entirely absent -> False (never crashes)",
      r["is_ten_percent_owner"] is False)

# --------------------------------------------------------------------------- #
# PART A1 (continued): director/officer who is ALSO a 10% owner stays
# excluded from the 10%-only bucket - the exact BLKB/director-fixture
# distinction the Director's own TESTS list asks for, now proven with
# the "true"-written form (the old literal-"1"-only parser would have
# already handled a "1"-written version of this correctly, so this
# check is only meaningful with "true").
# --------------------------------------------------------------------------- #

with mock.patch.object(insider_engine.requests, "get",
                        return_value=_FakeResp(_form4_xml("true", "false", "true",
                                                           owner_name="A Director Who Also Owns 10%"))):
    r = insider_engine._parse_form4("http://fake/a1-director-and-10pct")
check("[A1] director+10%-owner written with 'true' -> is_ten_percent_owner=False "
      "(still counted as a director, matches TASK 127 PART D4's own 'directors first' rule)",
      r["is_ten_percent_owner"] is False)

with mock.patch.object(insider_engine.requests, "get",
                        return_value=_FakeResp(_form4_xml("false", "true", "true",
                                                           owner_name="An Officer Who Also Owns 10%"))):
    r = insider_engine._parse_form4("http://fake/a1-officer-and-10pct")
check("[A1] officer+10%-owner written with 'true' -> is_ten_percent_owner=False",
      r["is_ten_percent_owner"] is False)

# --------------------------------------------------------------------------- #
# PART A1 audit: _flag() is the ONLY place in insider_engine.py/
# insider_store.py that reads a Form 4 "0"/"1"-style boolean text
# field - per the Director's own "check every other place... and fix
# those too" instruction. Confirmed via direct source search (both
# files) during this task's own investigation; asserted here so a
# future second such read-site is caught by this same test.
# --------------------------------------------------------------------------- #

_src_engine = inspect.getsource(insider_engine)
_src_store = inspect.getsource(insider_store)
_strip_one_count = _src_engine.count('strip() == "1"') + _src_store.count('strip() == "1"')
check("[A1] no OTHER place in insider_engine.py/insider_store.py still does the old "
      "literal-'1'-only boolean read (the fixed _flag() itself no longer does either)",
      _strip_one_count == 0)

# --------------------------------------------------------------------------- #
# PART A2: one-off reset + guard
# --------------------------------------------------------------------------- #

print("\nPART A2: one-off is_ten_percent_owner reset + guard")

insider_store.add_filing("BLKB", "sec", "4", link="http://a2/blkb", is_ten_percent_owner=0)
insider_store.add_filing("SLDE", "sec", "4", link="http://a2/slde", is_ten_percent_owner=0)
insider_store.add_filing("ACT", "sec", "4", link="http://a2/act", is_ten_percent_owner=1)
insider_store.add_filing("NEVERCHECKED", "sec", "4", link="http://a2/nc", is_ten_percent_owner=None)

check("[A2] recheck_done starts False (fresh test DB)", insider_store.ten_percent_flag_recheck_done() is False)

_logged = []
insider_engine.reset_ten_percent_owner_flags_for_recheck_once(log=lambda m: _logged.append(m))
check("[A2] resets exactly the 2 False/0 rows (BLKB, SLDE) - never the True (ACT) or NULL (NEVERCHECKED) row",
      insider_store.get_ten_percent_owner_flag("BLKB", "http://a2/blkb") is None
      and insider_store.get_ten_percent_owner_flag("SLDE", "http://a2/slde") is None
      and insider_store.get_ten_percent_owner_flag("ACT", "http://a2/act") is True)
check("[A2] NEVERCHECKED (already NULL) stays NULL, not touched a second way",
      insider_store.get_ten_percent_owner_flag("NEVERCHECKED", "http://a2/nc") is None)
check("[A2] logs '10% flag re-check: 2 rows reset'",
      any("10% flag re-check: 2 rows reset" in m for m in _logged))
check("[A2] recheck_done is now True", insider_store.ten_percent_flag_recheck_done() is True)

_logged2 = []
insider_engine.reset_ten_percent_owner_flags_for_recheck_once(log=lambda m: _logged2.append(m))
check("[A2] a second call is a no-op - never logs again (guard holds)", _logged2 == [])
check("[A2] a second call never re-resets ACT's own True flag back to NULL",
      insider_store.get_ten_percent_owner_flag("ACT", "http://a2/act") is True)

# The reset's own rows are now NULL, so the EXISTING backfill machinery
# should pick them back up and re-parse them with the fixed parser -
# proving the full A2 lifecycle, not just the reset step in isolation.
with mock.patch.object(insider_engine, "_parse_form4",
                        return_value={"person": "Clearlake Capital Group, L.P.", "action": "SELL",
                                      "quantity": 8000000.0, "price": 51.77,
                                      "is_ten_percent_owner": True}), \
     mock.patch.object(insider_engine.time, "sleep"):
    insider_engine.backfill_ten_percent_owner_flags(limit=50, log=lambda *a: None)
check("[A2] after reset, the existing backfill re-parses BLKB's row and sets the "
      "(now-correct) True flag - the reset genuinely re-flags rows, not just blanks them",
      insider_store.get_ten_percent_owner_flag("BLKB", "http://a2/blkb") is True)

# --------------------------------------------------------------------------- #
# PART A2 wiring: the deploy-time backfill thread calls the reset
# BEFORE the ordinary backfill, inside the same lock (never a second,
# unlocked call site that could race the first).
# --------------------------------------------------------------------------- #

_src_sched = inspect.getsource(scheduler_engine)
_thread_def_idx = _src_sched.find("def _run_insider_ten_percent_backfill")
_thread_src = _src_sched[_thread_def_idx:_thread_def_idx + 3500] if _thread_def_idx != -1 else ""
_reset_idx = _thread_src.find("reset_ten_percent_owner_flags_for_recheck_once")
_backfill_idx = _thread_src.find("run_full_backfill_ten_percent_owner_flags")
check("[A2] scheduler_engine.py's deploy-time thread (_run_insider_ten_percent_backfill) "
      "calls the reset", _thread_def_idx != -1 and _reset_idx != -1)
check("[A2] ...and calls it BEFORE the ordinary backfill, inside that SAME deploy-time "
      "thread (reset must run first each deploy) - a separate, earlier admin 'run now' call "
      "site elsewhere in the file (TASK 109) that calls the backfill alone is a different, "
      "manual on-demand trigger and is correctly NOT where this guard runs",
      _reset_idx != -1 and _backfill_idx != -1 and _reset_idx < _backfill_idx)

# --------------------------------------------------------------------------- #
# PART A card-extras integration: a 10%-only "true" seller moves from
# the main Insider figure to "10% holder only" - the Director's own
# BLKB/SLDE live symptom, end to end through card_extras_engine.py.
# --------------------------------------------------------------------------- #

print("\nPART A card extras integration")

insider_store.add_filing(
    "BLKBTEST", "sec", "Form 4",
    filed_at="2026-12-20T00:00:00", person="Clearlake Capital Group, L.P.",
    action="SELL", quantity=8000000, price=51.77,
    link="http://a2/blkbtest", is_ten_percent_owner=True,
)
with mock.patch.object(card_extras_engine.insider_engine, "is_foreign_private_issuer_sec",
                        return_value=False):
    result = card_extras_engine.check_insider_activity("BLKBTEST", market="US")
check("[A] BLKBTEST's only filing is a 10%-only 'true' seller -> excluded from the main "
      "insider direction/count (never inflates the ordinary director/officer figure)",
      result["direction"] == "None" and result["count"] == 0)
check("[A] ...and IS surfaced separately as ten_percent_holder (Selling, 1, ~-414m)",
      result["ten_percent_holder"] is not None
      and result["ten_percent_holder"]["direction"] == "Selling"
      and result["ten_percent_holder"]["count"] == 1)

# --------------------------------------------------------------------------- #
# PART B: VALE headline display (st.text/st.code) + raw-titles
# instrumentation + uncapped repr() logging
# --------------------------------------------------------------------------- #

print("\nPART B: C6 panel display + instrumentation")

import app as sdd_app  # noqa: E402

_src_app = inspect.getsource(sdd_app)
_c6_start = _src_app.find("#### C6. Headline relevance check")
_c6_section = _src_app[_c6_start:_c6_start + 4000]

check("[B1] Kept/Dropped lines render via st.text() (byte-for-byte, no markdown "
      "reinterpretation), never st.write()/st.markdown()",
      'st.text("Kept: "' in _c6_section and 'st.text("Dropped: "' in _c6_section
      and 'st.write("Kept: "' not in _c6_section and 'st.write("Dropped: "' not in _c6_section)

check("[B2] a collapsed 'Raw titles' section exists per ticker",
      "Raw titles" in _c6_section and "st.expander(" in _c6_section)
check("[B2] the raw-titles section shows repr() of titles (hidden/invisible characters visible)",
      "{item.get('title')!r}" in _c6_section)

_src_hrc = inspect.getsource(sdd_app._run_task127_headline_relevance_check)
check("[B3] _run_task127_headline_relevance_check() logs repr() for EVERY fetched title of "
      "the 3 C6 tickers, bypassing portfolio_news_engine's own 20-line-per-process cap",
      "{item.get('title')!r}" in _src_hrc and "raw title" in _src_hrc)
check("[B2] kept_items_raw/dropped_items_raw (the real item dicts, not just title strings) "
      "are stored on each row for the Raw titles expander to read",
      '"kept_items_raw"' in _src_hrc and '"dropped_items_raw"' in _src_hrc)


def _fake_item(title, source="yfinance"):
    return {"title": title, "description": "", "publisher": "x", "link": "",
            "published": None, "source": source, "domain": ""}


with mock.patch.object(sdd_app.portfolio_news_engine, "_fetch_yf_news", return_value=[_fake_item("Vale posts record output")]), \
     mock.patch.object(sdd_app.portfolio_news_engine, "_fetch_asx_announcements", return_value=[]), \
     mock.patch.object(sdd_app.portfolio_news_engine, "_fetch_gdelt", return_value=[]), \
     mock.patch.object(sdd_app.portfolio_news_engine, "_fetch_google_news", return_value=[]), \
     mock.patch.object(sdd_app.portfolio_news_engine, "_fetch_newsapi",
                        return_value=[_fake_item("Unrelated story about a mining valley", source="newsapi")]), \
     mock.patch.object(sdd_app.portfolio_news_engine, "_queries_for_relevance_filtered_fetch", return_value=["Vale S.A."]):
    _result = sdd_app._run_task127_headline_relevance_check()
_vale_row = next(r for r in _result["rows"] if r["ticker"] == "VALE")
check("[B4] the Kept title list never contains any single-character element for this run "
      "(confirms the CURRENT pipeline does not exhibit the character-split symptom with "
      "well-formed fetcher output - consistent with the source audit finding no bug in the "
      "current fetch/filter code; the live symptom, if it recurs, will now be caught by the "
      "uncapped repr() log and the Raw titles expander on the next real run)",
      all(len(t) > 1 for t in _vale_row["kept_titles"]))
check("[B4] kept_items_raw holds real item dicts (title+source), not bare strings",
      all(isinstance(i, dict) and "source" in i for i in _vale_row["kept_items_raw"]))


print()
print(f"TASK 137 RESULTS: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
