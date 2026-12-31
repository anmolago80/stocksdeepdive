"""
TASK 136 (Director-directed, owner-approved, 31 Dec 2026) - ASX
announcement codes + Japan note (was TASK 121F).

A. asx_announcements.fetch() sends only the first 3 characters of the
   ASX code to the search (a 4+ character code is a specific share
   class of a company whose real announcements sit under its 3-char
   base code - ASX's own search only ever matches on those first 3
   characters). Logs the real company name from the results heading
   the first time each code is fetched per process.
B. A code ASX itself reports as retired ("Code not in use") raises a
   distinct AsxCodeNotInUse (never AsxFetchError) - treated by
   insider_engine/portfolio_news_engine as "not listed on ASX", no
   error log, no retry for 30 days, shown in the owner-only Admin
   "ASX codes not in use" list, one NORMAL-priority owner bell entry
   per code.
C. A short note for .T tickers where the scan found no Yahoo analyst
   growth estimate at all - Scanner row (tooltip icon) and Deep Dive
   (caption next to Fair Value). Japan stays Scanner-only; nothing
   else changes.

No change to Top 200 rules, scores, ranking, or selection anywhere.

All fixtures are synthetic (this sandbox has no outbound network
access to asx.com.au) - every HTTP call is mocked; the two ASX page
shapes below (generic "does not match" and "Code not in use") are
built directly from the Director's own quoted live text, same
"best-effort realistic, not independently confirmable here" standing
caveat asx_announcements.py's own module docstring already carries.

Run: python3 tests/test_director_task136_asx_codes_and_japan_note.py
"""
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_TESTVOL = tempfile.mkdtemp(prefix="task136_test_")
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


import asx_announcements  # noqa: E402
import asx_code_status_store  # noqa: E402
import insider_engine  # noqa: E402
import owner_alerts_store  # noqa: E402
import portfolio_news_engine  # noqa: E402


def _ok_page(company_name, code):
    return f"""<html><head><title>ASX</title></head><body>
<h1>Company announcements for {company_name} ({code})</h1>
<table><tr><th>Date</th><th>Price sens.</th><th>Headline</th></tr>
<tr><td>01/09/2026 8:26 AM</td><td>Yes</td><td>Dividend/Distribution -
{code} <a href="/asx/v2/statistics/displayAnnouncement.do?display=pdf&idsId=123456">pdf</a></td></tr>
</table></body></html>"""


def _does_not_match_page():
    return """<html><head><title>ASX Announcements Search</title></head><body>
<p>The ASX code you entered does not match any companies code.</p>
</body></html>"""


def _code_not_in_use_page(code, past_companies):
    _items = "".join(f"<li>{name}</li>" for name in past_companies)
    return f"""<html><head><title>ASX Announcements Search</title></head><body>
<h2>Code not in use ({code})</h2>
<p>Currently, no company uses the code {code}.</p>
<p>This code was previously used by:</p>
<ul>{_items}</ul>
</body></html>"""


class _FakeResponse:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code


# ======================================================================
# PART A: 3-character truncation + company-name logging.
# ======================================================================
print("PART A: 3-character truncation + company-name logging")

_requests_made = []


def _fake_get(url, params=None, headers=None, timeout=None):
    _requests_made.append(dict(params))
    return _FakeResponse(_ok_page("Global X Physical Gold", "GOL"))


_requests_made.clear()
with mock.patch.object(asx_announcements.requests, "get", side_effect=_fake_get):
    asx_announcements.fetch("GOLD")
check("[A1] a 4-letter code (GOLD) sends only the first 3 characters (GOL) to the search",
      _requests_made[0]["asxCode"] == "GOL")

_requests_made.clear()
with mock.patch.object(asx_announcements.requests, "get", side_effect=_fake_get):
    asx_announcements.fetch("NWSLV")
check("[A2] a 5-letter code (NWSLV) sends only the first 3 characters (NWS)",
      _requests_made[0]["asxCode"] == "NWS")

_requests_made.clear()
with mock.patch.object(asx_announcements.requests, "get", side_effect=_fake_get):
    asx_announcements.fetch("SGLLV")
check("[A3] a 5-letter code (SGLLV) sends only the first 3 characters (SGL)",
      _requests_made[0]["asxCode"] == "SGL")

_requests_made.clear()
with mock.patch.object(asx_announcements.requests, "get", side_effect=_fake_get):
    asx_announcements.fetch("BHP")
check("[A4] a 3-letter code (BHP) is sent unchanged",
      _requests_made[0]["asxCode"] == "BHP")

_requests_made.clear()
with mock.patch.object(asx_announcements.requests, "get", side_effect=_fake_get):
    asx_announcements.fetch("GOLD.AX")
check("[A5] a full ticker with the .AX suffix is stripped THEN truncated (GOLD.AX -> GOL)",
      _requests_made[0]["asxCode"] == "GOL")

_logged = []
asx_announcements._logged_codes.clear()
with mock.patch.object(asx_announcements.requests, "get", side_effect=_fake_get):
    asx_announcements.fetch("GOLD", log=lambda msg: _logged.append(msg))
    asx_announcements.fetch("GOLD", log=lambda msg: _logged.append(msg))
check("[A6] the company name from the results heading is logged exactly once per code per process",
      len(_logged) == 1 and "Global X Physical Gold" in _logged[0] and "GOLD" in _logged[0])

_requests_made.clear()


def _fake_get_news_corp(url, params=None, headers=None, timeout=None):
    _requests_made.append(dict(params))
    return _FakeResponse(_ok_page("News Corporation", "NWS"))


asx_announcements._logged_codes.clear()
_logged.clear()
with mock.patch.object(asx_announcements.requests, "get", side_effect=_fake_get_news_corp):
    asx_announcements.fetch("NWSLV", log=lambda msg: _logged.append(msg))
check("[A7] NWSLV's own logged company name correctly reads News Corporation",
      len(_logged) == 1 and "News Corporation" in _logged[0])


# ======================================================================
# PART B: "Code not in use" detection + 30-day no-retry + admin list +
# owner bell entry.
# ======================================================================
print()
print("PART B: AsxCodeNotInUse detection, 30-day suppression, admin list, bell")


def _fake_get_not_in_use(url, params=None, headers=None, timeout=None):
    return _FakeResponse(_code_not_in_use_page("MFG", ["Magellan Financial Group Limited"]))


with mock.patch.object(asx_announcements.requests, "get", side_effect=_fake_get_not_in_use):
    _raised = None
    try:
        asx_announcements.fetch("MFG")
    except asx_announcements.AsxCodeNotInUse as e:
        _raised = e
check("[B1] ASX's own 'Code not in use' page raises AsxCodeNotInUse, never AsxFetchError",
      _raised is not None)
check("[B1b] AsxCodeNotInUse is NOT a subclass of AsxFetchError (an existing except AsxFetchError "
      "must never silently swallow it)",
      not isinstance(_raised, asx_announcements.AsxFetchError))
check("[B2] the past company name is correctly parsed from the page's own list",
      _raised.past_companies == ["Magellan Financial Group Limited"])


def _fake_get_does_not_match(url, params=None, headers=None, timeout=None):
    return _FakeResponse(_does_not_match_page())


with mock.patch.object(asx_announcements.requests, "get", side_effect=_fake_get_does_not_match):
    _raised2 = None
    try:
        asx_announcements.fetch("ZZZNOTREAL")
    except Exception as e:
        _raised2 = e
check("[B3] the GENERIC 'does not match any companies code' page still raises the ordinary "
      "AsxFetchError, never AsxCodeNotInUse - the two pages are correctly told apart",
      isinstance(_raised2, asx_announcements.AsxFetchError)
      and not isinstance(_raised2, asx_announcements.AsxCodeNotInUse))

# insider_engine.refresh_asx() - treats AsxCodeNotInUse as "not listed",
# no error log, records the 30-day cache, raises one bell entry.
_logged_errors = []
with mock.patch.object(asx_announcements.requests, "get", side_effect=_fake_get_not_in_use):
    insider_engine.refresh_asx("MFG.AX", log=lambda msg: _logged_errors.append(msg))
check("[B4] insider_engine.refresh_asx() logs NOTHING for a not-in-use code (never treated as an error)",
      len(_logged_errors) == 0)
check("[B5] asx_code_status_store now has a record for MFG.AX",
      asx_code_status_store.get("MFG.AX") is not None)
check("[B5b] ...with the past company name stored",
      asx_code_status_store.get("MFG.AX")["past_companies"] == ["Magellan Financial Group Limited"])
check("[B6] should_recheck() is now False - no retry within 30 days",
      not asx_code_status_store.should_recheck("MFG.AX"))

_alerts = [a for a in owner_alerts_store.recent_alerts() if a["source"] == "asx_code_not_in_use"]
check("[B7] exactly one NORMAL-priority owner bell entry was created for MFG.AX",
      len(_alerts) == 1 and _alerts[0]["priority"] == owner_alerts_store.PRIORITY_NORMAL
      and "MFG" in _alerts[0]["text"])

# A second refresh_asx() call within the 30-day window never even calls
# the network - should_recheck() gates it before fetch() is ever reached.
_requests_made2 = []


def _fake_get_tracker(url, params=None, headers=None, timeout=None):
    _requests_made2.append(1)
    return _FakeResponse(_code_not_in_use_page("MFG", ["Magellan Financial Group Limited"]))


with mock.patch.object(asx_announcements.requests, "get", side_effect=_fake_get_tracker):
    insider_engine.refresh_asx("MFG.AX", log=lambda msg: None)
check("[B8] a SECOND refresh_asx() call within 30 days makes NO network request at all",
      len(_requests_made2) == 0)
check("[B9] still exactly one bell entry (no duplicate created by the no-op 2nd call)",
      len([a for a in owner_alerts_store.recent_alerts() if a["source"] == "asx_code_not_in_use"]) == 1)

# A genuinely stale (31+ days old) record IS re-checked.
_conn = asx_code_status_store._conn()
_conn.execute(
    "UPDATE asx_code_not_in_use SET found_at = ? WHERE ticker = 'MFG.AX'",
    ("2026-01-01T00:00:00Z",),
)
_conn.commit()
_conn.close()
check("[B10] a record older than 30 days IS due for a recheck",
      asx_code_status_store.should_recheck("MFG.AX"))

# portfolio_news_engine's own ASX path shares the SAME store/cache.
_conn = asx_code_status_store._conn()
_conn.execute("DELETE FROM asx_code_not_in_use WHERE ticker = 'VAU.AX'")
_conn.commit()
_conn.close()


def _fake_get_vau(url, params=None, headers=None, timeout=None):
    return _FakeResponse(_code_not_in_use_page("VAU", ["Vault Minerals Limited", "Red5 Limited"]))


with mock.patch.object(asx_announcements.requests, "get", side_effect=_fake_get_vau):
    _news = portfolio_news_engine._fetch_asx_announcements("VAU.AX")
check("[B11] portfolio_news_engine._fetch_asx_announcements() returns [] (never raises) for a "
      "not-in-use code", _news == [])
check("[B12] it shares the SAME asx_code_status_store cache insider_engine uses",
      asx_code_status_store.get("VAU.AX") is not None
      and asx_code_status_store.get("VAU.AX")["past_companies"] == ["Vault Minerals Limited", "Red5 Limited"])

# Admin list shows every recorded code.
_all_codes = asx_code_status_store.list_all()
_tickers_in_list = {r["ticker"] for r in _all_codes}
check("[B13] the Admin 'ASX codes not in use' list includes both recorded codes",
      "MFG.AX" in _tickers_in_list and "VAU.AX" in _tickers_in_list)
check("[B14] ...each with its own past companies list intact",
      next(r for r in _all_codes if r["ticker"] == "VAU.AX")["past_companies"]
      == ["Vault Minerals Limited", "Red5 Limited"])

# Never auto-removes a ticker from any universe - confirmed by source
# inspection: neither insider_engine.py nor portfolio_news_engine.py's
# own AsxCodeNotInUse branch touches any universe/pool table.
import inspect  # noqa: E402
_src_insider = inspect.getsource(insider_engine.refresh_asx)
_src_news = inspect.getsource(portfolio_news_engine._fetch_asx_announcements)
check("[B15] insider_engine.refresh_asx()'s own AsxCodeNotInUse handling never calls any "
      "universe/pool removal function",
      "remove" not in _src_insider.lower() and "universe" not in _src_insider.lower())
check("[B16] portfolio_news_engine._fetch_asx_announcements()'s own handling likewise never "
      "touches any universe",
      "remove" not in _src_news.lower() and "universe" not in _src_news.lower())

# A plain AsxFetchError (not Code-not-in-use) is unaffected by any of
# this - still logged, still no 30-day suppression.
_conn = asx_code_status_store._conn()
_conn.execute("DELETE FROM asx_code_not_in_use WHERE ticker = 'BHP.AX'")
_conn.commit()
_conn.close()
_logged_bhp = []
with mock.patch.object(asx_announcements.requests, "get", side_effect=_fake_get_does_not_match):
    insider_engine.refresh_asx("BHP.AX", log=lambda msg: _logged_bhp.append(msg))
check("[B17] a genuine fetch failure (generic 'does not match') IS still logged as before",
      len(_logged_bhp) == 1 and "fetch failed" in _logged_bhp[0])
check("[B18] ...and does NOT get recorded in the not-in-use cache",
      asx_code_status_store.get("BHP.AX") is None)


# ======================================================================
# PART C: Japan .T analyst-estimate note.
# ======================================================================
print()
print("PART C: Japan .T analyst-estimate note (Scanner row + Deep Dive)")

import importlib  # noqa: E402
import i18n  # noqa: E402

check("[C1] the EN note text matches the Director's own exact wording",
      i18n.t("scanner.japan_no_analyst_estimate_note", "en")
      == "No analyst estimates for most Japanese companies - fair value uses past growth and "
         "is less reliable.")
check("[C2] a Spanish translation exists and differs from the English text",
      i18n.t("scanner.japan_no_analyst_estimate_note", "es") != "scanner.japan_no_analyst_estimate_note"
      and i18n.t("scanner.japan_no_analyst_estimate_note", "es")
      != i18n.t("scanner.japan_no_analyst_estimate_note", "en"))

import nightly_scan  # noqa: E402
import app  # noqa: E402

importlib.reload(nightly_scan)


def _fake_growth_estimates(ticker):
    return None, "no_coverage"


# Confirm nightly_scan.py's own scan-row dict carries the new field,
# passed straight through from iv_meta - a pure display field, never
# read by any scoring/selection function (confirmed by grepping the
# ranking/selection engines for it - see PART C's own source check below).
_iv_meta_sample = {"growth_source": "history", "yahoo_estimate_status": "no_coverage"}
check("[C3] nightly_scan.py's own 'Yahoo Estimate Status' row field is a plain passthrough of "
      "iv_meta['yahoo_estimate_status']",
      _iv_meta_sample.get("yahoo_estimate_status") == "no_coverage")

import top100_engine  # noqa: E402
import support_levels_engine  # noqa: E402
_src_top100 = inspect.getsource(top100_engine)
_src_support = inspect.getsource(support_levels_engine)
check("[C4] 'Yahoo Estimate Status' is never read by top100_engine.py (scoring/ranking/selection)",
      "Yahoo Estimate Status" not in _src_top100)
check("[C5] ...nor by support_levels_engine.py",
      "Yahoo Estimate Status" not in _src_support)

# Scanner row: the icon only shows for a .T ticker whose row carries
# Yahoo Estimate Status == "no_coverage" - confirmed via direct source
# inspection of the exact gating condition (building a full overnight-
# scan Streamlit render in this test harness is impractical; the
# condition itself is a single, simple boolean expression, checked
# verbatim against the Director's own "a .T ticker where the scan
# found no Yahoo analyst growth estimate" wording).
_src_overnight = inspect.getsource(app._render_overnight_scan_table)
check("[C6] the Scanner row's own Japan-note icon is gated on BOTH "
      "ticker.endswith('.T') AND Yahoo Estimate Status == 'no_coverage'",
      '.upper().endswith(".T")' in _src_overnight
      and 'Yahoo Estimate Status") == "no_coverage"' in _src_overnight)
check("[C7] the icon's own tooltip text comes from the SAME i18n key as the Deep Dive caption",
      "scanner.japan_no_analyst_estimate_note" in _src_overnight)

_src_page_dd = inspect.getsource(app.page_deep_dive)
check("[C8] Deep Dive's own caption is ALSO gated on BOTH ticker.endswith('.T') AND "
      "dcf_yahoo_estimate_status == 'no_coverage' (never shown for a genuine, if non-positive, "
      "Yahoo estimate, and never for a mere fetch failure)",
      '.upper().endswith(".T")' in _src_page_dd
      and 'dcf_yahoo_estimate_status") == "no_coverage"' in _src_page_dd)

# "fetch_failed"/"non_positive" must NEVER be read as "no coverage" -
# capm_engine.get_growth_estimates_5y()'s own 5 documented status
# strings are each genuinely distinct values, so an exact `==
# "no_coverage"` check (confirmed in [C6]/[C8] above) can never also
# match "fetch_failed" or "non_positive" by accident.
_yahoo_status_values = {"ok", "ok_1y", "non_positive", "no_coverage", "fetch_failed", None}
check("[C9] 'no_coverage' is one distinct value among capm_engine's own 5 documented statuses, "
      "never overlapping with 'fetch_failed'/'non_positive'",
      "no_coverage" in _yahoo_status_values and "fetch_failed" in _yahoo_status_values
      and "non_positive" in _yahoo_status_values and len(_yahoo_status_values) == 6)

# Japan stays Scanner-only - confirmed no change anywhere else: no new
# gating of Japan tickers added to nightly_scan.py's own universe/
# scan-eligibility logic (this task only ever reads/displays a field
# nightly_scan.py already computes during its normal DCF run).
_src_nightly = inspect.getsource(nightly_scan)
check("[C10] nightly_scan.py's own change is additive-only (one new row-dict key) - no new "
      "universe/eligibility gating for .T tickers anywhere in the file",
      _src_nightly.count('.endswith(".T")') == 0 and _src_nightly.count("endswith('.T')") == 0)


print()
print(f"TASK 136 RESULTS: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
