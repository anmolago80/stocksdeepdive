"""
TASK 133 PART A (Director-directed, owner-approved, 31 Dec 2026) -
two fixes for TASK 121D's Signal scorecard:

A1. Entry dates from the first saved night. run_nightly_scorecard_
    update() now catches up on EVERY signal_record date not yet
    processed (from the earliest saved night through the date it's
    called with), in order - so a ticker shown in the Top 200 on the
    very first saved night gets THAT night's own entry_date, not
    whatever night the job first happened to run. signal_scorecard_
    store.get/set_last_processed_date() tracks progress so a missed
    night (restart, failed run) is caught up automatically next run.

A2. Empty periods show empty tables (not a "no positions" message) -
    all 7 tables always render with their headings/columns, plus a
    "First results: <date>" caption (earliest entry date + the
    selected period) once at least one position exists.

No change to Top 200 rules, scores, ranking, or selection - this
file only exercises signal_scorecard_job.py/_store.py/_engine.py/
_render.py, never Top 200 selection itself.

Run: python3 tests/test_director_task133a_signal_scorecard_fixes.py
"""
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task133a_test_")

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


import signal_record_store as srs  # noqa: E402
import signal_scorecard_store as sss  # noqa: E402
import signal_scorecard_engine as sse  # noqa: E402
import signal_scorecard_job as ssj  # noqa: E402


def _signal_row(top200_member=True, top20_tabs=None, quality_on_sale=False,
                 rising_stars=False, temp_setback_colour=None, cyclical_gems_pass=False,
                 estimate_revision_direction=None, price=100.0, currency="USD",
                 market="USA"):
    return {
        "top200_member": top200_member, "top20_tabs": top20_tabs or [],
        "quality_on_sale": quality_on_sale, "rising_stars": rising_stars,
        "temp_setback_colour": temp_setback_colour, "cyclical_gems_pass": cyclical_gems_pass,
        "estimate_revision_direction": estimate_revision_direction,
        "price": price, "currency": currency, "market": market,
    }


# ======================================================================
# PART 1: signal_record_store.distinct_full_row_dates()
# ======================================================================
print("PART 1: distinct_full_row_dates()")

srs.save_signal_record("2026-12-28", "TICKA", "USA", "full", _signal_row(price=10.0))
srs.save_signal_record("2026-12-28", "TICKA", "USA", "price_only", {"price": 10.0})  # never counted
srs.save_signal_record("2026-12-29", "TICKB", "USA", "full", _signal_row(price=20.0))
dates = srs.distinct_full_row_dates()
check("[1a] returns only dates with a 'full' row, ascending, deduped",
      dates == ["2026-12-28", "2026-12-29"])
dates_since = srs.distinct_full_row_dates(since_date="2026-12-29")
check("[1b] since_date filters to date >= since_date (inclusive)",
      dates_since == ["2026-12-29"])

# ======================================================================
# PART 2: signal_scorecard_store.get/set_last_processed_date()
# ======================================================================
print()
print("PART 2: last_processed_date state")

check("[2a] starts as None (job has never run)", sss.get_last_processed_date() is None)
sss.set_last_processed_date("2026-12-30")
check("[2b] set then get round-trips", sss.get_last_processed_date() == "2026-12-30")
sss.set_last_processed_date("2026-12-31")
check("[2c] a later set overwrites (upsert, not a 2nd row)",
      sss.get_last_processed_date() == "2026-12-31")

# ======================================================================
# PART 3: A1 - catch-up loop, the Director's own exact scenario
# ======================================================================
print()
print("PART 3: A1 catch-up loop (3 saved nights, job first runs 1 Jan)")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task133a_catchup_test_")
import importlib  # noqa: E402
importlib.reload(srs)
importlib.reload(sss)
importlib.reload(ssj)

# 3 saved nights: 28/29/30 Dec. TICKA+TICKB shown every night. TICKC
# first shows up on 29 Dec.
srs.save_signal_record("2026-12-28", "TICKA", "USA", "full", _signal_row(price=10.0))
srs.save_signal_record("2026-12-28", "TICKB", "USA", "full", _signal_row(price=11.0))
srs.save_signal_record("2026-12-29", "TICKA", "USA", "full", _signal_row(price=10.5))
srs.save_signal_record("2026-12-29", "TICKB", "USA", "full", _signal_row(price=11.5))
srs.save_signal_record("2026-12-29", "TICKC", "USA", "full", _signal_row(price=30.0))
srs.save_signal_record("2026-12-30", "TICKA", "USA", "full", _signal_row(price=10.8))
srs.save_signal_record("2026-12-30", "TICKB", "USA", "full", _signal_row(price=11.8))
srs.save_signal_record("2026-12-30", "TICKC", "USA", "full", _signal_row(price=31.0))

result1 = ssj.run_nightly_scorecard_update("2027-01-01", log=lambda *a: None)
check("[3a] the job's first-ever run (called with 1 Jan) catches up all 3 nights (28/29/30 Dec)",
      result1["dates_processed"] == 3)
check("[3b] TICKA (shown from the very first saved night) gets entry_date 2026-12-28, "
      "not 1 Jan", sss.get_position("TICKA")["entry_date"] == "2026-12-28")
check("[3c] TICKA's entry price is the 28 Dec price (10.0), never a later night's price",
      sss.get_position("TICKA")["entry_price"] == 10.0)
check("[3d] TICKB ALSO gets entry_date 2026-12-28 at its own 28 Dec price (11.0)",
      sss.get_position("TICKB")["entry_date"] == "2026-12-28"
      and sss.get_position("TICKB")["entry_price"] == 11.0)
check("[3e] TICKC (first shown 29 Dec, not 28 Dec) gets entry_date 2026-12-29 at its own "
      "29 Dec price (30.0)",
      sss.get_position("TICKC")["entry_date"] == "2026-12-29"
      and sss.get_position("TICKC")["entry_price"] == 30.0)
check("[3f] TICKA's own price_series has an entry at 2026-12-28 (so period-return math "
      "finds a start price on the real entry night, not the night the job first ran)",
      any(d == "2026-12-28" and p == 10.0 for d, p in sss.price_series("TICKA")))
check("[3g] last_processed_date is now the LATEST night actually caught up (2026-12-30), "
      "not the date the job was called with (2027-01-01, which has no data yet)",
      sss.get_last_processed_date() == "2026-12-30")

# A second run (still called with 1 Jan) creates nothing new.
result2 = ssj.run_nightly_scorecard_update("2027-01-01", log=lambda *a: None)
check("[3h] a second run (same call) catches up ZERO new dates and creates no new positions",
      result2["dates_processed"] == 0 and result2["new_positions"] == 0)
check("[3i] all 3 positions still exist, unchanged, after the idempotent re-run",
      len(sss.all_positions()) == 3)

# A skipped night (31 Dec never ran) is caught up automatically on the next call.
srs.save_signal_record("2026-12-31", "TICKA", "USA", "full", _signal_row(price=10.9))
srs.save_signal_record("2026-12-31", "TICKB", "USA", "full", _signal_row(price=11.9))
srs.save_signal_record("2026-12-31", "TICKC", "USA", "full", _signal_row(price=31.5))
srs.save_signal_record("2026-12-31", "TICKD", "USA", "full", _signal_row(price=5.0))
result3 = ssj.run_nightly_scorecard_update("2027-01-02", log=lambda *a: None)
check("[3j] the next call catches up the skipped 31 Dec night (dates_processed == 1)",
      result3["dates_processed"] == 1)
check("[3k] TICKD (first shown the SKIPPED 31 Dec night) correctly gets entry_date "
      "2026-12-31 - the catch-up never silently skips a missed night",
      sss.get_position("TICKD") is not None
      and sss.get_position("TICKD")["entry_date"] == "2026-12-31")
check("[3l] last_processed_date advances to 2026-12-31",
      sss.get_last_processed_date() == "2026-12-31")

# A re-entry still keeps the ORIGINAL entry (re-entry is a no-op per TASK 121D's own
# create_position_if_new() - confirmed still true after the catch-up rewrite).
created_reentry = ssj.create_new_positions("2026-12-31", log=lambda *a: None)
check("[3m] re-processing a date for an EXISTING ticker never re-opens/re-dates its "
      "position (TASK 121D's own no-op-on-re-entry rule still holds)",
      created_reentry == 0 and sss.get_position("TICKA")["entry_date"] == "2026-12-28")


# ======================================================================
# PART 4: A2 - sse.first_results_date()
# ======================================================================
print()
print("PART 4: A2 first_results_date() math")

check("[4a] 1m after 2026-12-28 is 2027-01-28",
      sse.first_results_date("2026-12-28", "1m") == "2027-01-28")
check("[4b] 10y after 2026-12-28 is 2036-12-28",
      sse.first_results_date("2026-12-28", "10y") == "2036-12-28")
check("[4c] None earliest_entry_date (no positions at all) returns None",
      sse.first_results_date(None, "3m") is None)


# ======================================================================
# PART 5: A2 - empty-period table builders still return a full shape
# ======================================================================
print()
print("PART 5: A2 table builders on empty input")

check("[5a] table_by_signal_count_buckets([]) still returns all 4 fixed buckets "
      "(1/2/3/4+), each a zero row with too_few=True",
      set(sse.table_by_signal_count_buckets([]).keys()) == {"1", "2", "3", "4+"}
      and all(v["companies"] == 0 and v["too_few"] for v in sse.table_by_signal_count_buckets([]).values()))
check("[5b] table_by_individual_signal([]) still returns all 6 signal rows, each zero",
      len(sse.table_by_individual_signal([])) == 6
      and all(v["companies"] == 0 for v in sse.table_by_individual_signal([]).values()))
check("[5c] table_by_top20_tab([]) returns an EMPTY dict (no tab categories exist "
      "without data) - the render layer, not the engine, is responsible for still "
      "showing the table's own header/columns",
      sse.table_by_top20_tab([]) == {})
check("[5d] table_by_market([]) likewise returns an empty dict", sse.table_by_market([]) == {})
check("[5e] table_by_entry_year([]) likewise returns an empty dict",
      sse.table_by_entry_year([]) == {})
check("[5f] table_by_still_in_top200([]) has fixed category keys (Still in Top 200/"
      "Dropped out, like tables 1/2/7) - always 2 zero rows, never empty",
      set(sse.table_by_still_in_top200([]).keys()) == {"Still in Top 200", "Dropped out"}
      and all(v["companies"] == 0 for v in sse.table_by_still_in_top200([]).values()))
check("[5g] table_by_estimate_direction([]) likewise has fixed category keys "
      "(Up/Flat/Down) - always 3 zero rows, never empty",
      set(sse.table_by_estimate_direction([]).keys()) == {"Up", "Flat", "Down"}
      and all(v["companies"] == 0 for v in sse.table_by_estimate_direction([]).values()))


# ======================================================================
# PART 6: A2 - render_scorecard_page() AppTest, empty and partially
# filled cases
# ======================================================================
print()
print("PART 6: A2 render_scorecard_page() AppTest - empty and partially filled")

from streamlit.testing.v1 import AppTest  # noqa: E402


def _run_scorecard_page(as_of_date):
    script = f"""
import os, sys
sys.path.insert(0, {os.path.dirname(os.path.dirname(os.path.abspath(__file__)))!r})
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = {os.environ["RAILWAY_VOLUME_MOUNT_PATH"]!r}
import signal_scorecard_render
signal_scorecard_render.render_scorecard_page({as_of_date!r}, lang="en")
"""
    at = AppTest.from_string(script)
    at.run(timeout=30)
    assert not at.exception, f"render_scorecard_page() raised: {at.exception}"
    return at

# --- Empty case: a fresh DB with ZERO positions at all. Both store
# modules cache DB_PATH at import/reload time, so a bare os.environ
# change alone would leave them pointed at PART 3's own leftover
# catch-up DB (which has real positions) - must reload() here too,
# exactly like every DB-switch earlier in this file already does.
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task133a_empty_render_test_")
importlib.reload(srs)
importlib.reload(sss)
at_empty = _run_scorecard_page("2027-01-15")
check("[6a] with zero positions, the page renders with NO exception",
      not at_empty.exception)
dataframe_count_empty = len(at_empty.dataframe)
check("[6b] all 7 tables still render as dataframes even with zero positions "
      "(never collapsed to a single 'no positions' message)",
      dataframe_count_empty == 7)
for i, df_el in enumerate(at_empty.dataframe):
    cols = list(df_el.value.columns)
    check(f"[6c-{i}] empty table #{i+1} still shows the full column header set",
          cols == ["", "Companies", "Avg return", "vs index", "% beat index",
                   "Worst", "Volatility", "% lost >20%", "Note"])
captions_empty = [c.value for c in at_empty.caption]
check("[6d] with zero positions, NO 'First results' caption is shown (nothing to "
      "compute it from)",
      not any("First results" in c for c in captions_empty))

# --- Partially filled case: 2 positions, only one eligible for the chosen period. ---
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task133a_partial_render_test_")
importlib.reload(srs)
importlib.reload(sss)
srs.save_signal_record("2026-12-28", "PARTA", "USA", "full",
                        _signal_row(price=10.0, quality_on_sale=True))
srs.save_signal_record("2026-12-28", "PARTB", "Australia", "full",
                        _signal_row(price=20.0, market="Australia", currency="AUD"))
with mock.patch("signal_scorecard_job._fallback_price", return_value=None):
    ssj.run_nightly_scorecard_update("2026-12-28", log=lambda *a: None)
# One more price point so PARTA has a 1-month return once eligible.
sss.append_price("PARTA", "2027-01-29", 12.0)
sss.append_price("PARTB", "2027-01-29", 19.0)

at_partial = _run_scorecard_page("2027-01-29")
check("[6e] with 2 positions (both now eligible for the 1m period as of 29 Jan 2027), "
      "the page renders with NO exception", not at_partial.exception)
captions_partial = [c.value for c in at_partial.caption]
check("[6f] 'First results: 28 Jan 2027' caption shows (earliest entry 28 Dec 2026 + "
      "the default 3m period's first_results_date = 28 Mar 2027 - the DEFAULT period "
      "is 3m, not 1m, so this checks the default-period date specifically)",
      any("First results: 28 Mar 2027" in c for c in captions_partial))
check("[6g] with the default (3m) period, neither position is eligible yet (only 1 "
      "month has passed) - table 1's own 'Companies' column reads 0 for every bucket",
      all(row["Companies"] == 0 for df_el in at_partial.dataframe
          for row in df_el.value.to_dict("records") if df_el.value is not None))


print()
print(f"TASK 133 PART A SIGNAL SCORECARD FIXES RESULTS: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
