"""
TASK 132 (Director-directed, urgent, 30 Dec 2026) - the insider
backfill was looping live and hammering SEC: "[insider_engine]
backfill_ten_percent_owner_flags: 30 of 30 checked filing(s) updated"
every ~4s continuously since 12:12 UTC, with the owner's own 12:36
UTC Card extras export still showing every one of 226 tickers' own
"10% holder only" column empty (BLKB/SLDE/ACT unchanged).

Investigation note (reported in full to the Director, not glossed
over): insider_store.add_filing()'s own ON CONFLICT ... DO UPDATE SET
ALREADY includes "is_ten_percent_owner = COALESCE(excluded.is_ten_
percent_owner, is_ten_percent_owner)" on this branch's own base
(main @ a264413) - that specific missing-column bug was fixed earlier
THIS SAME SESSION, in commit c885a66 (TASK 129 PARTS B-E), before
TASK 130 PART 1 even built the backfill loop this task is fixing. A
direct single-process repro (seed 5 NULL rows, mock a successful
parse, run run_full_backfill_ten_percent_owner_flags()) updates 5,
leaves 0 missing, and returns stalled=False cleanly on this branch's
own unmodified code - the COALESCE write mechanism itself works.
The most likely explanation for the LIVE symptom is the (already
diagnosed, not-yet-deployed) 2-process race TASK 130 PART 1's own
fix round 1/2 (363c1af/5f95f2b, cherry-picked onto this branch)
fixes, combined with a backlog large enough that 24 minutes of
'30 of 30' batches genuinely hadn't reached BLKB/SLDE/ACT's own rows
yet in the oldest-created_at-first processing order.

Regardless of the EXACT root cause, this task's own 2 NEW safety
nets below GUARANTEE the loop cannot hammer SEC indefinitely:
  1. A row only counts as "updated" once RE-READ back from the store
     and confirmed no longer NULL (insider_store.get_ten_percent_
     owner_flag()) - never trusted from the parse result alone.
  2. A hard ceiling of max(2 x the NULL-row count at this call's own
     start, 500) total SEC requests per run_full_backfill_ten_
     percent_owner_flags() call, independent of the "stalled" check.
Plus the single-process lock + 0.25s pacing fix (cherry-picked from
task130a2-review, commits 363c1af/5f95f2b) so both real processes
stop racing each other.

Audit (item 5): every OTHER ON CONFLICT upsert in insider_store.py
(set_foreign_issuer_flag, mark_fetched, set_buyback_summary) and
card_extras_store.py (save_result) was checked - each one's own DO
UPDATE SET clause lists EVERY column from its own INSERT VALUES list;
none have the missing-column pattern. No other fix needed.

All fixtures are synthetic. No outbound network - every yfinance/SEC
call is mocked.

Run: python3 tests/test_director_task132_insider_backfill_loop_fix.py
"""
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task132_test_")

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


import insider_store as ist  # noqa: E402
import insider_engine as ie  # noqa: E402


# ======================================================================
# PART 1: re-writing an existing row sets the flag.
# ======================================================================
print("PART 1: add_filing() upsert sets is_ten_percent_owner, re-read confirms it")

ist.add_filing("TESTCO", "sec", "Form 4", filed_at="2026-01-01", person="P",
               action="SELL", quantity=100, price=10.0, link="https://sec.gov/t1", raw_title="r")
check("[1a] a brand-new row's own flag starts NULL",
      ist.get_ten_percent_owner_flag("TESTCO", "https://sec.gov/t1") is None)

ist.add_filing("TESTCO", "sec", "Form 4", filed_at="2026-01-01", person="P",
               action="SELL", quantity=100, price=10.0, link="https://sec.gov/t1", raw_title="r",
               is_ten_percent_owner=True)
check("[1b] re-writing the SAME (ticker, source, link) row with a real flag value "
      "sets it - the exact UPSERT path the backfill relies on",
      ist.get_ten_percent_owner_flag("TESTCO", "https://sec.gov/t1") is True)

ist.add_filing("TESTCO2", "sec", "Form 4", link="https://sec.gov/t2", is_ten_percent_owner=False)
check("[1c] a FALSE flag (a genuine 'not a 10% owner' answer, not a parse failure) "
      "ALSO correctly clears NULL - False is a real, valid answer",
      ist.get_ten_percent_owner_flag("TESTCO2", "https://sec.gov/t2") is False)

ist.add_filing("TESTCO", "sec", "Form 4", filed_at="2026-01-02", person="P2",
               link="https://sec.gov/t1", raw_title="r2")
check("[1d] a LATER upsert that passes is_ten_percent_owner=None (unknown this time) "
      "never erases the already-good True from [1b] - COALESCE only fills NULL, "
      "never overwrites a real value with an unknown one",
      ist.get_ten_percent_owner_flag("TESTCO", "https://sec.gov/t1") is True)


# ======================================================================
# PART 2: backfill completes on a fixture of existing NULL rows in one
# pass, exactly one fetch per row.
# ======================================================================
print()
print("PART 2: full backfill completes in one pass, exactly 1 fetch per row")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task132_test2_")
import importlib  # noqa: E402
importlib.reload(ist)
importlib.reload(ie)

for i in range(5):
    ist.add_filing(f"T{i}", "sec", "Form 4", filed_at="2026-01-01", person="P",
                    link=f"https://sec.gov/x{i}", raw_title="r")
check("[2a] 5 NULL rows seeded", len(ist.sec_filings_missing_ten_percent_flag(limit=50)) == 5)

_fetch_calls = []


def _fake_parse_form4(url, log=print):
    _fetch_calls.append(url)
    return {"person": "P", "action": "SELL", "quantity": 1, "price": 1,
            "is_ten_percent_owner": True}


with mock.patch("insider_engine._parse_form4", side_effect=_fake_parse_form4):
    with mock.patch("insider_engine.time.sleep"):
        updated, stalled = ie.run_full_backfill_ten_percent_owner_flags(batch_size=50, log=lambda *a: None)

check("[2b] run_full_backfill_ten_percent_owner_flags() updates exactly 5, not stalled",
      updated == 5 and stalled is False)
check("[2c] exactly ONE fetch per row - 5 total, never duplicated/retried",
      len(_fetch_calls) == 5 and len(set(_fetch_calls)) == 5)
check("[2d] 0 rows remain missing", len(ist.sec_filings_missing_ten_percent_flag(limit=50)) == 0)


# ======================================================================
# PART 3: a fixture where the parse returns None stops after one
# batch (stalled).
# ======================================================================
print()
print("PART 3: a permanently-unparseable row stalls after exactly one batch")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task132_test3_")
importlib.reload(ist)
importlib.reload(ie)

for i in range(3):
    ist.add_filing(f"STUCK{i}", "sec", "Form 4", link=f"https://sec.gov/s{i}", raw_title="r")

_stuck_calls = []


def _always_none(url, log=print):
    _stuck_calls.append(url)
    return {"person": None, "action": None, "quantity": None, "price": None,
            "is_ten_percent_owner": None}


with mock.patch("insider_engine._parse_form4", side_effect=_always_none):
    with mock.patch("insider_engine.time.sleep"):
        updated, stalled = ie.run_full_backfill_ten_percent_owner_flags(batch_size=50, log=lambda *a: None)

check("[3a] 0 updated, stalled=True", updated == 0 and stalled is True)
check("[3b] stops after exactly ONE batch (3 fetches - the stuck rows' own total count, "
      "never retried in an inner loop)", len(_stuck_calls) == 3)
check("[3c] the 3 stuck rows stay NULL (never falsely marked resolved)",
      len(ist.sec_filings_missing_ten_percent_flag(limit=50)) == 3)


# ======================================================================
# PART 4: the write-succeeds-but-re-read-still-NULL case - the NEW
# re-read-based "updated" counting catches what the OLD parse-result-
# only counting would have missed.
# ======================================================================
print()
print("PART 4: a write that doesn't actually land is caught by the re-read check")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task132_test4_")
importlib.reload(ist)
importlib.reload(ie)

ist.add_filing("GHOST", "sec", "Form 4", link="https://sec.gov/g1", raw_title="r")


def _parses_fine_but_never_persists(url, log=print):
    return {"person": "P", "action": "SELL", "quantity": 1, "price": 1,
            "is_ten_percent_owner": True}


# Simulate "the write never actually lands" by patching add_filing() to
# a no-op for this exact link - the OLD algorithm (trusting the parse
# result alone) would have counted this as updated=1; the NEW re-read
# check correctly reports updated=0 since the stored flag is STILL NULL.
with mock.patch("insider_engine._parse_form4", side_effect=_parses_fine_but_never_persists):
    with mock.patch("insider_engine.time.sleep"):
        with mock.patch("insider_store.add_filing"):  # the "write never lands" simulation
            _updated_single_batch = ie.backfill_ten_percent_owner_flags(limit=50, log=lambda *a: None)
check("[4a] backfill_ten_percent_owner_flags() reports 0 updated when the write doesn't "
      "actually persist (re-read still finds NULL), even though the parse itself "
      "succeeded with a real True/False value - the exact gap the OLD parse-result-"
      "only counting would have missed",
      _updated_single_batch == 0)


# ======================================================================
# PART 5: the hard ceiling stops a forced infinite case.
# ======================================================================
print()
print("PART 5: hard ceiling stops a forced-infinite scenario")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task132_test5_")
importlib.reload(ist)
importlib.reload(ie)

# 10 NULL rows - a tiny backlog, so the ceiling floor (500) dominates
# over 2x the starting count (20). Force "infinite" by having every
# batch genuinely update rows (real progress, never triggering the
# "stalled" check) but IMMEDIATELY re-create a fresh NULL row after
# each one resolves, so the NULL count never reaches 0 - the ONLY
# thing that can stop this is the hard ceiling.
for i in range(10):
    ist.add_filing(f"INF{i}", "sec", "Form 4", link=f"https://sec.gov/inf{i}", raw_title="r")

_forced_infinite_counter = {"n": 10}


def _resolve_and_spawn_another(url, log=print):
    # Every call "resolves" one row (a real True) AND immediately
    # seeds a brand-new NULL row, so count_sec_filings_missing_ten_
    # percent_flag() never drops to 0 on its own.
    _forced_infinite_counter["n"] += 1
    ist.add_filing(f"INF{_forced_infinite_counter['n']}", "sec", "Form 4",
                    link=f"https://sec.gov/inf{_forced_infinite_counter['n']}", raw_title="r")
    return {"person": "P", "action": "SELL", "quantity": 1, "price": 1,
            "is_ten_percent_owner": True}


with mock.patch("insider_engine._parse_form4", side_effect=_resolve_and_spawn_another):
    with mock.patch("insider_engine.time.sleep"):
        updated, stalled = ie.run_full_backfill_ten_percent_owner_flags(batch_size=5, log=lambda *a: None)

check("[5a] the run STOPS (returns) rather than looping forever - this check running "
      "at all proves the hard ceiling fired", True)
check("[5b] stalled=True (the ceiling counts as a stop-and-retry-later condition, "
      "same contract as the ordinary stalled check)", stalled is True)
check(f"[5c] real progress WAS made (updated={updated} > 0) - this is NOT the ordinary "
      "stalled-with-zero-progress case; only the hard ceiling could have stopped this",
      updated > 0)
check("[5d] the ceiling is max(2x10, 500) = 500 total SEC requests (the floor, since "
      "2x10=20 < 500) - confirmed exactly: 10 seed rows + 500 ghost-spawning fetches "
      "= 510 total _parse_form4 calls, never drastically more",
      _forced_infinite_counter["n"] == 10 + 500)


# ======================================================================
# PART 6: insider_store.count_sec_filings_missing_ten_percent_flag()
# and get_ten_percent_owner_flag() - direct unit checks.
# ======================================================================
print()
print("PART 6: new store helper functions")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task132_test6_")
importlib.reload(ist)

check("[6a] count starts at 0 for a fresh DB", ist.count_sec_filings_missing_ten_percent_flag() == 0)
for i in range(7):
    ist.add_filing(f"CNT{i}", "sec", "Form 4", link=f"https://sec.gov/c{i}", raw_title="r")
check("[6b] count reflects every NULL row, UNCAPPED (unlike sec_filings_missing_ten_"
      "percent_flag()'s own default limit=50) - confirmed with a count higher than a "
      "small LIMIT would show", ist.count_sec_filings_missing_ten_percent_flag() == 7)
ist.add_filing("CNT0", "sec", "Form 4", link="https://sec.gov/c0", is_ten_percent_owner=True)
check("[6c] count drops by exactly 1 once that one row is resolved",
      ist.count_sec_filings_missing_ten_percent_flag() == 6)

check("[6d] get_ten_percent_owner_flag() on a NON-EXISTENT row returns None, never raises",
      ist.get_ten_percent_owner_flag("NOPE", "https://sec.gov/nope") is None)


print()
print(f"TASK 132 INSIDER BACKFILL LOOP FIX RESULTS: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
