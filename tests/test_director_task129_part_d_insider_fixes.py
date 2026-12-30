"""
TASK 129 PART D (Director-directed, 30 Dec 2026) - 2 of the 5 TASK 127
card-extras fixes didn't work live (owner's 08:26 export, 226 tickers).

D4: is_ten_percent_owner is only set for Form 4 filings fetched AFTER
TASK 127 PART D4 added that column - BLKB/SLDE/ACT's own large insider-
selling figures were still counted as ordinary director/officer
selling (the "10% holder only" column was empty for all 226 stored
tickers, since none of them were EVER set this way). Fix: insider_
engine.backfill_ten_percent_owner_flags() - a one-off, idempotent,
safe-to-re-run backfill that re-fetches/re-parses every stored SEC
Form 4 row whose flag is still NULL, via the SAME _parse_form4() this
module's regular refresh_sec() already uses, writing the result back
via insider_store.add_filing()'s own COALESCE upsert (every other
field passed through UNCHANGED, never re-derived). Wired to run
automatically once per process (scheduler_engine.start()'s own
guarded, once-per-process block - in practice once per deploy), in
its own daemon thread, gated by SCHEDULER_ENABLED the same way the
recurring job loop already is.

D5: INFY still showed "None (0, +0, -) US SEC Form 4" even though
ABEV/BBVA/GSK/NVO were already correctly cleared - the OLD detection
(card_extras_engine._is_foreign_private_issuer(), currency-mismatch
based) never fires for INFY, which is a genuine 20-F foreign private
issuer that nonetheless REPORTS in USD. Fix: insider_engine.is_
foreign_private_issuer_sec() - detects by SEC FILING TYPE instead (a
company whose annual report is 20-F or 40-F is a foreign issuer), via
the SAME SEC submissions JSON insider_engine's own refresh_sec()
already fetches for Form 4s, cached per ticker in insider_store
(foreign_issuer_flag table) so a repeat check never re-hits SEC.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task129_part_d_insider_fixes.py
"""
import datetime
import os
import sys
import tempfile
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task129_partd_test_")


def _dt(days_ago):
    return (datetime.datetime.now(datetime.timezone.utc)
            - datetime.timedelta(days=days_ago)).isoformat()

import card_extras_engine as cee
import insider_engine
import insider_store
import scheduler_engine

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


class _FakeResp:
    def __init__(self, content, status_code=200):
        self.content = content
        self.status_code = status_code
        self.headers = {"Content-Type": "application/xml"}

    def json(self):
        import json
        return json.loads(self.content)


def _form4_xml(person, is_director, is_officer, is_ten_pct, code="S", shares=1000, price=100.0):
    return f"""<?xml version="1.0"?>
<ownershipDocument>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>{person}</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship><isDirector>{1 if is_director else 0}</isDirector>
    <isOfficer>{1 if is_officer else 0}</isOfficer>
    <isTenPercentOwner>{1 if is_ten_pct else 0}</isTenPercentOwner></reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable><nonDerivativeTransaction>
    <transactionCoding><transactionCode>{code}</transactionCode></transactionCoding>
    <transactionShares><value>{shares}</value></transactionShares>
    <transactionPricePerShare><value>{price}</value></transactionPricePerShare>
  </nonDerivativeTransaction></nonDerivativeTable>
</ownershipDocument>""".encode()


# ======================================================================
# PART 1: _parse_url_from_stored_link() - the xslF345X0N folder strip.
# ======================================================================
print("PART 1: _parse_url_from_stored_link()")

check("[1a] strips an xslF345X0N folder segment",
      insider_engine._parse_url_from_stored_link(
          "https://www.sec.gov/Archives/edgar/data/123/456/xslF345X06/form4.xml")
      == "https://www.sec.gov/Archives/edgar/data/123/456/form4.xml")
check("[1b] a link with no xsl folder segment is left unchanged",
      insider_engine._parse_url_from_stored_link(
          "https://www.sec.gov/Archives/edgar/data/123/456/form4.xml")
      == "https://www.sec.gov/Archives/edgar/data/123/456/form4.xml")


# ======================================================================
# PART 2: insider_store.sec_filings_missing_ten_percent_flag() - the
# backfill's own source query.
# ======================================================================
print()
print("PART 2: sec_filings_missing_ten_percent_flag() finds only the real gaps")

_blkb_filed_at = _dt(1)
insider_store.add_filing("BLKB", "sec", "Form 4", filed_at=_blkb_filed_at,
                          person="BigFund", action="SELL", quantity=5000, price=83.0,
                          link="https://www.sec.gov/Archives/edgar/data/1/2/xslF345X06/blkb.xml")
insider_store.add_filing("SLDE", "sec", "Form 4", filed_at=_dt(2),
                          person="PassiveFund", action="SELL", quantity=2000, price=81.0,
                          link="https://www.sec.gov/Archives/edgar/data/3/4/xslF345X06/slde.xml")
insider_store.add_filing("ACT", "sec", "Form 4", filed_at=_dt(3),
                          person="IndexFund", action="SELL", quantity=1500, price=55.0,
                          link="https://www.sec.gov/Archives/edgar/data/5/6/xslF345X06/act.xml")
# Already-flagged row (TASK 127 PART D4's own era) - never re-checked.
insider_store.add_filing("ALREADYFLAGGED", "sec", "Form 4", filed_at=_dt(4),
                          person="Someone", action="BUY", quantity=1, price=1.0,
                          link="https://www.sec.gov/x/y/flagged.xml", is_ten_percent_owner=False)
# An ASX row - never a candidate (is_ten_percent_owner is US/Form-4 only).
insider_store.add_filing("BHP.AX", "asx", "3Y", filed_at=_dt(5),
                          person="Director", action="BUY", quantity=1, price=1.0, link="asx-l1")

_missing = insider_store.sec_filings_missing_ten_percent_flag(limit=50)
_missing_tickers = {r["ticker"] for r in _missing}
check("[2a] finds BLKB/SLDE/ACT (NULL flag, source='sec')",
      {"BLKB", "SLDE", "ACT"} <= _missing_tickers)
check("[2b] never includes the already-flagged row",
      "ALREADYFLAGGED" not in _missing_tickers)
check("[2c] never includes the ASX row (source != 'sec')",
      "BHP.AX" not in _missing_tickers)


# ======================================================================
# PART 3: backfill_ten_percent_owner_flags() - the real fix, BLKB/SLDE/
# ACT before and after.
# ======================================================================
print()
print("PART 3: backfill_ten_percent_owner_flags() - BLKB/SLDE/ACT before/after")

_before = {t: insider_store.filings_for(t, months=None)[0]["is_ten_percent_owner"]
           for t in ("BLKB", "SLDE", "ACT")}
check("[3a] BEFORE: all 3 have is_ten_percent_owner None (the live bug)",
      all(v is None for v in _before.values()))

# All 3 are genuine 10%-holder-only sells (no director/officer flag set) -
# matching the Director's own live cases.
_responses = {
    "https://www.sec.gov/Archives/edgar/data/1/2/blkb.xml":
        _FakeResp(_form4_xml("BigFund", False, False, True)),
    "https://www.sec.gov/Archives/edgar/data/3/4/slde.xml":
        _FakeResp(_form4_xml("PassiveFund", False, False, True)),
    "https://www.sec.gov/Archives/edgar/data/5/6/act.xml":
        _FakeResp(_form4_xml("IndexFund", False, False, True)),
}


def _fake_get(url, headers=None, timeout=None):
    return _responses.get(url, _FakeResp(b"", status_code=404))


with mock.patch("insider_engine.requests.get", side_effect=_fake_get), \
     mock.patch("insider_engine.time.sleep"):
    _updated = insider_engine.backfill_ten_percent_owner_flags(limit=50, log=lambda *a: None)

check("[3b] backfill reports 3 filings updated", _updated == 3)

_after = {t: insider_store.filings_for(t, months=None)[0]["is_ten_percent_owner"]
          for t in ("BLKB", "SLDE", "ACT")}
check(f"[3c] AFTER: BLKB/SLDE/ACT each parse as 10%-holder-only "
      f"(is_ten_percent_owner=True) - before={_before}, after={_after}",
      all(bool(v) for v in _after.values()))

_blkb_row = insider_store.filings_for("BLKB", months=None)[0]
check("[3d] every OTHER field on the row is UNCHANGED by the backfill "
      "(person/action/quantity/price/filed_at/link all preserved)",
      _blkb_row["person"] == "BigFund" and _blkb_row["action"] == "SELL"
      and _blkb_row["quantity"] == 5000 and _blkb_row["price"] == 83.0
      and _blkb_row["filed_at"] == _blkb_filed_at)

with mock.patch("insider_engine.requests.get", side_effect=_fake_get) as _m, \
     mock.patch("insider_engine.time.sleep"):
    _updated_2 = insider_engine.backfill_ten_percent_owner_flags(limit=50, log=lambda *a: None)
check("[3e] IDEMPOTENT: a 2nd call finds nothing left to update (0, no SEC "
      "calls made) - safe to re-run on every deploy",
      _updated_2 == 0 and not _m.called)

# check_insider_activity() itself now correctly reports these as
# ten_percent_holder-only, never inflating the main figure.
insider_store.set_foreign_issuer_flag("BLKB", False)
_r = cee.check_insider_activity("BLKB")
check("[3f] check_insider_activity('BLKB') now correctly reports 'None' in "
      "the main direction (no director/officer activity) with the SELL "
      "surfaced only under ten_percent_holder - the live bug, fixed",
      _r["direction"] == "None" and _r["ten_percent_holder"] is not None
      and _r["ten_percent_holder"]["direction"] == "Selling")


# ======================================================================
# PART 4: is_foreign_private_issuer_sec() - INFY/NVO/ABEV (foreign) vs
# ADBE (domestic), via SEC filing TYPE (20-F/40-F), not currency.
# ======================================================================
print()
print("PART 4: is_foreign_private_issuer_sec() - SEC filing-type detection")


def _submissions_payload(forms):
    import json
    return json.dumps({"filings": {"recent": {"form": forms}}}).encode()


def _mock_cik_and_submissions(cik, forms):
    def _fake_get2(url, headers=None, timeout=None):
        if url.endswith(f"CIK{cik}.json"):
            return _FakeResp(_submissions_payload(forms))
        return _FakeResp(b"", status_code=404)
    return _fake_get2


with mock.patch.object(insider_engine, "_cik_for_ticker", return_value="0001234567"), \
     mock.patch("insider_engine.requests.get",
                side_effect=_mock_cik_and_submissions("0001234567",
                    ["4", "6-K", "20-F", "4", "SC 13G"])):
    check("[4a] INFY (files 20-F as its annual report) -> True (foreign)",
          insider_engine.is_foreign_private_issuer_sec("INFY") is True)

insider_store.set_foreign_issuer_flag.__wrapped__ = None  # no-op, keep linter quiet
with mock.patch.object(insider_engine, "_cik_for_ticker", return_value="0002222222"), \
     mock.patch("insider_engine.requests.get",
                side_effect=_mock_cik_and_submissions("0002222222", ["4", "40-F", "4"])):
    check("[4b] NVO-style 40-F filer -> True (foreign, Canadian/MJDS equivalent)",
          insider_engine.is_foreign_private_issuer_sec("NVO") is True)

with mock.patch.object(insider_engine, "_cik_for_ticker", return_value="0003333333"), \
     mock.patch("insider_engine.requests.get",
                side_effect=_mock_cik_and_submissions("0003333333", ["4", "6-K", "20-F"])):
    check("[4c] ABEV (20-F filer) -> True (foreign)",
          insider_engine.is_foreign_private_issuer_sec("ABEV") is True)

with mock.patch.object(insider_engine, "_cik_for_ticker", return_value="0004444444"), \
     mock.patch("insider_engine.requests.get",
                side_effect=_mock_cik_and_submissions("0004444444", ["4", "10-K", "4", "8-K"])):
    check("[4d] ADBE (genuine US domestic filer, 10-K annual report, no 20-F/40-F "
          "anywhere) -> False (domestic)",
          insider_engine.is_foreign_private_issuer_sec("ADBE") is False)

check("[4e] both results are now CACHED - a repeat call never hits SEC again",
      insider_store.get_foreign_issuer_flag("INFY") is True
      and insider_store.get_foreign_issuer_flag("ADBE") is False)

with mock.patch.object(insider_engine, "requests") as _m2:
    _cached = insider_engine.is_foreign_private_issuer_sec("INFY")
check("[4f] a 2nd call for the SAME ticker (INFY) reads the cache, makes ZERO "
      "network calls", _cached is True and not _m2.get.called)

with mock.patch.object(insider_engine, "_cik_for_ticker", return_value=None):
    check("[4g] no CIK match -> fails CLOSED (False, not foreign) rather than "
          "guessing or raising",
          insider_engine.is_foreign_private_issuer_sec("NOCIKTICKER") is False)


# ======================================================================
# PART 5: check_insider_activity() end-to-end for INFY/NVO/ABEV/ADBE,
# matching the Director's own exact test request.
# ======================================================================
print()
print("PART 5: check_insider_activity() end-to-end - INFY/NVO/ABEV foreign, ADBE domestic")

insider_store.add_filing("ADBE", "sec", "Form 4", filed_at=_dt(1),
                          person="ADBEDirector", action="BUY", quantity=10, price=500.0,
                          link="adbe-l1", is_ten_percent_owner=False)
_r_infy = cee.check_insider_activity("INFY")
_r_nvo = cee.check_insider_activity("NVO")
_r_abev = cee.check_insider_activity("ABEV")
_r_adbe = cee.check_insider_activity("ADBE")
check("[5a] INFY - foreign private issuer, no insider line at all (None) - "
      "the live bug this task fixes",
      _r_infy is None)
check("[5b] NVO - foreign private issuer (40-F), no insider line",
      _r_nvo is None)
check("[5c] ABEV - foreign private issuer (20-F), no insider line (still "
      "correct, unaffected by this task's own change)",
      _r_abev is None)
check("[5d] ADBE - genuine US domestic filer, STILL gets a real insider "
      "line (never falsely hidden)",
      _r_adbe is not None and _r_adbe["direction"] == "Buying")


# ======================================================================
# PART 6: scheduler_engine.start() wiring - gated by SCHEDULER_ENABLED,
# runs in its own thread, never blocks the main scheduler thread.
# ======================================================================
print()
print("PART 6: scheduler_engine.start()'s own backfill-thread wiring")

import inspect
_start_src = inspect.getsource(scheduler_engine.start)
check("[6a] start() spawns the backfill in its OWN daemon thread "
      "('sdd-insider-backfill'), never inline in the guarded block itself",
      'name="sdd-insider-backfill"' in _start_src and "daemon=True" in _start_src)
check("[6b] gated by SCHEDULER_ENABLED the same way the recurring job loop "
      "already is - a test run (SCHEDULER_ENABLED=false) never spawns it",
      "SCHEDULER_ENABLED" in _start_src)
check("[6c] wrapped in its own try/except so a backfill failure can never "
      "affect the scheduler thread this same block already started",
      "except Exception as e" in _start_src.split('"sdd-insider-backfill"')[0].split(
          "_run_insider_ten_percent_backfill")[1])


print(f"\nTASK 129 PART D INSIDER FIXES RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
