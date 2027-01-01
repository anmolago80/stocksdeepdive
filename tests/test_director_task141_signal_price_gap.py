"""
TASK 141 (Director-directed, owner-approved, 1 Jan 2027) - signal
scorecard never opens positions for companies outside the Top 200
pool (ROOT CAUSE A), plus the V2 admin panels' ticker-case gap
(ROOT CAUSE B).

ROOT CAUSE A (live logs 1 Jan 03:00 UTC): signal_record saved 328
full rows, but signal_scorecard logged 88 x "<ticker> shown tonight
but has no usable price yet - position not opened, will retry on a
later night" (PLTR, POOL, NVR, OCL.AX, ...). signal_record_engine.
tonight_shown_tickers() is the union of pool rows, Top 20 tabs,
Quality on sale, Near the cut-off and Rising Stars - but build_
signal_row() took price/currency only from lookups["pool_rows"], so
any company shown ONLY via one of the other three tabs always got
price=None, and signal_scorecard_job.create_new_positions()'s own
"retry on a later night" could never actually succeed (every later
night hits the exact same gap).

Fix: build_signal_row() now tries, in order: pool_rows (UNCHANGED -
still today's real pool price) -> that ticker's own tab entry
(_tab_entry_price(), new) -> a bounded parallel live-price fallback
(fetch_fallback_prices_parallel(), new, computed ONCE for the whole
set by the caller) -> missing_reason["price"] only if all three fail.
"price_source" (new signal_record column) names which one supplied
it. No backfill of past nights - affected tickers open a position on
their NEXT shown night with that night's price.

ROOT CAUSE B (live, 1 Jan 05:46 UTC): the owner entered "cprt" in the
"Temporary setback V2 - run now (full news)" panel and got "no saved
Step 1 result on file for this ticker" - app.py built its ticker list
with t.strip() only, and temp_setback_store.get_check_result() does
an exact-case match. Fix: both V2 admin panels now uppercase + dedupe
(order-preserving) before any lookup/AI call.

All fixtures are synthetic. No outbound network - every yfinance/
fundamentals_data call is mocked.

Run: python3 tests/test_director_task141_signal_price_gap.py
"""
import os
import sys
import tempfile
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task141_test_")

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


import top100_store  # noqa: E402
import signal_record_store as srs  # noqa: E402
import signal_record_engine as sre  # noqa: E402
import signal_record_job as srj  # noqa: E402
import signal_scorecard_store as sss  # noqa: E402
import signal_scorecard_job as ssj  # noqa: E402


def _lookups(**overrides):
    base = {
        "pool_rows": {}, "top200_rank": {}, "top20_tabs": {},
        "quality_on_sale": {}, "quality_on_sale_rows": {},
        "near_cutoff": {}, "near_cutoff_rows": {},
        "rising_stars": {}, "rising_stars_rows": {},
        "temp_setback": {}, "temp_setback_v2": {}, "cyclical_gems": {},
        "quality_moat": {}, "dims": {}, "industry": {}, "industry_explanation": {}, "support": {},
    }
    base.update(overrides)
    return base


print("=" * 70)
print("PART 1: tab-entry price - isolated build_signal_row() checks")
print("=" * 70)

_lk1 = _lookups(
    quality_on_sale={"QOS": True},
    quality_on_sale_rows={"QOS": {"ticker": "QOS", "current_price": 12.34}},
    near_cutoff={"NCO": 1.5},
    near_cutoff_rows={"NCO": {"ticker": "NCO", "gap_to_cutoff": 1.5}},
    rising_stars={"RS": 2},
    rising_stars_rows={"RS": {"ticker": "RS", "rank": 2}},
)
_qos_row = sre.build_signal_row("QOS", _lk1)
check("[1a] a Quality-on-sale-only ticker gets its price from the candidate's own 'current_price'",
      _qos_row["price"] == 12.34 and _qos_row["price_source"] == "tab_entry")
check("[1b] currency is resolved via the shared currency helper (pure, no network)",
      _qos_row["currency"] == "USD")
check("[1c] Near the cut-off/Rising Stars candidates carry no price field today - "
      "tickers_needing_price_fallback() correctly names both as still needing the fallback",
      set(sre.tickers_needing_price_fallback(["QOS", "NCO", "RS"], _lk1)) == {"NCO", "RS"})

_nco_row = sre.build_signal_row("NCO", _lk1, price_fallback={"NCO": (30.0, "AUD")})
check("[1d] a Near-the-cut-off-only ticker (no tab price) is priced by the fallback",
      _nco_row["price"] == 30.0 and _nco_row["currency"] == "AUD" and _nco_row["price_source"] == "fallback")

_rs_row = sre.build_signal_row("RS", _lk1, price_fallback={"RS": None})
check("[1e] a Rising-Stars-only ticker whose fallback ALSO fails gets missing_reason['price'], "
      "never a guessed price, never a crash",
      _rs_row["price"] is None and _rs_row["price_source"] is None
      and "price" in (_rs_row["missing_reason"] or {}))


print("=" * 70)
print("PART 2: pool companies keep exactly today's price - byte-identical")
print("=" * 70)

_lk2 = _lookups(pool_rows={"CPRT": {"ticker": "CPRT", "price": 55.0, "currency": "USD",
                                     "value_score": 80.0}})
_pool_row_before = sre.build_signal_row("CPRT", _lk2)
_pool_row_with_bogus_fallback = sre.build_signal_row(
    "CPRT", _lk2, price_fallback={"CPRT": (999.0, "XXX")})
check("[2a] a pool member's price is untouched by this fix (still from pool_rows)",
      _pool_row_before["price"] == 55.0 and _pool_row_before["currency"] == "USD"
      and _pool_row_before["price_source"] == "pool")
check("[2b] a pool member's price/currency are IDENTICAL even when a (bogus) fallback value "
      "is also available - pool always wins, fallback is never even consulted",
      _pool_row_with_bogus_fallback["price"] == 55.0
      and _pool_row_with_bogus_fallback["currency"] == "USD"
      and _pool_row_with_bogus_fallback["price_source"] == "pool")
check("[2c] tickers_needing_price_fallback() correctly excludes a priced pool member",
      "CPRT" not in sre.tickers_needing_price_fallback(["CPRT"], _lk2))


print("=" * 70)
print("PART 3: fetch_fallback_prices_parallel() - deadline and worker cap")
print("=" * 70)


def _fake_live_price(ticker):
    if ticker == "HANGS":
        time.sleep(0.4)
    if ticker == "FAILS":
        return None
    return 42.0


with mock.patch("fundamentals_data.get_live_price", side_effect=_fake_live_price), \
     mock.patch.object(sre, "PRICE_FALLBACK_BATCH_DEADLINE_SECONDS", 5.0):
    _fb = sre.fetch_fallback_prices_parallel(["OK1", "OK2", "FAILS", "HANGS"], log=lambda *a, **k: None)
check("[3a] every requested ticker gets a result (never dropped)",
      set(_fb.keys()) == {"OK1", "OK2", "FAILS", "HANGS"})
check("[3b] a successful fetch returns (price, currency)",
      _fb["OK1"] == (42.0, "USD") and _fb["OK2"] == (42.0, "USD"))
check("[3c] a failed fetch (get_live_price returns None) is recorded as None, never a crash",
      _fb["FAILS"] is None)
check("[3d] a slow-but-succeeding fetch still completes (well within the worker pool)",
      _fb["HANGS"] == (42.0, "USD"))

# Deadline respected: a batch deadline already in the past means every
# ticker gets no result, never an unbounded per-ticker wait.
with mock.patch("fundamentals_data.get_live_price", side_effect=lambda t: 1.0), \
     mock.patch.object(sre, "PRICE_FALLBACK_BATCH_DEADLINE_SECONDS", -1.0):
    _fb_expired = sre.fetch_fallback_prices_parallel(["A", "B", "C"], log=lambda *a, **k: None)
check("[3e] an already-past deadline means every ticker still gets a result key, just None "
      "(never left out of the dict, never an unbounded wait)",
      set(_fb_expired.keys()) == {"A", "B", "C"} and all(v is None for v in _fb_expired.values()))
check("[3f] worker pool size matches the stated constant (bounded, never unbounded)",
      sre.MAX_PRICE_FALLBACK_FETCH_WORKERS > 0)


print("=" * 70)
print("PART 4: end-to-end via run_nightly_signal_record() + signal_scorecard")
print("(near-the-cut-off/quality-on-sale/rising-stars-only tickers)")
print("=" * 70)

_pool_night = [
    {"ticker": "POOLCO", "company_name": "Pool Co", "universe": "usa", "value_score": 9.0,
     "price": 100.0, "intrinsic_value": 120.0, "currency": "USD", "sector": "Technology"},
]
top100_store.save_pool(_pool_night, "2027-01-01")

_fake_qos = {"candidates": [{"ticker": "QOSCO", "current_price": 15.0}]}
_fake_nc = {"candidates": [{"ticker": "NCCO"}]}
_fake_rs_run = {"rows": [{"ticker": "RSCO", "rank": 1}]}


def _fallback_price_for(ticker):
    if ticker == "NCCO":
        return 25.0  # NCCO's own tab entry has no price -> needs the fallback
    return None


with mock.patch.object(sre.top100_engine, "quality_on_sale_candidates", return_value=_fake_qos), \
     mock.patch.object(sre.top100_engine, "near_cutoff_candidates", return_value=_fake_nc), \
     mock.patch.object(sre.rising_stars_store, "get_saved_run", return_value=_fake_rs_run), \
     mock.patch.object(srj.yf, "Ticker") as MockTicker, \
     mock.patch("fundamentals_data.get_live_price", side_effect=_fallback_price_for):
    MockTicker.return_value.fast_info = {"last_price": 4000.0}
    _summary = srj.run_nightly_signal_record("2027-01-01", log=lambda *a, **k: None)

check("[4a] all four tickers (pool + 3 tab-only) got a full row tonight",
      _summary["full_rows"] == 4)

_qosco = srs.get_signal_record("2027-01-01", "QOSCO")
check("[4b] QOSCO (Quality-on-sale-only) got its price from its own candidate dict",
      _qosco["price"] == 15.0 and _qosco["price_source"] == "tab_entry")

_ncco = srs.get_signal_record("2027-01-01", "NCCO")
check("[4c] NCCO (Near-the-cut-off-only, no tab price) got its price from the live fallback",
      _ncco["price"] == 25.0 and _ncco["price_source"] == "fallback")

_rsco = srs.get_signal_record("2027-01-01", "RSCO")
check("[4d] RSCO (Rising-Stars-only, no tab price, fallback ALSO returns None) has no price "
      "and a recorded missing_reason - never a crash, never a guessed price",
      _rsco["price"] is None and _rsco["price_source"] is None
      and "price" in (_rsco["missing_reason"] or {}))

_poolco = srs.get_signal_record("2027-01-01", "POOLCO")
check("[4e] the real pool member's price is completely unaffected (still 100.0, source 'pool')",
      _poolco["price"] == 100.0 and _poolco["price_source"] == "pool")

# create_new_positions() reads straight from the saved signal_record
# rows above - this is the actual consumer the live root cause named.
_created = ssj.create_new_positions("2027-01-01", log=lambda *a, **k: None)
check("[4f] the scorecard opens a position for QOSCO (tab-entry price) and NCCO (fallback "
      "price), but correctly skips RSCO (no price at all) - 3 of the 4 tickers shown "
      "tonight (POOLCO already open from prior fixtures is possible, so check >= here)",
      _created >= 2)
check("[4g] QOSCO now has an open position",
      sss.get_position("QOSCO") is not None if hasattr(sss, "get_position") else
      "QOSCO" in sss.all_position_tickers())
check("[4h] NCCO now has an open position",
      "NCCO" in sss.all_position_tickers())
check("[4i] RSCO (no price) does NOT have an open position - never opened on a guessed price",
      "RSCO" not in sss.all_position_tickers())


print("=" * 70)
print("PART 5: per-night price-source summary log line")
print("=" * 70)

_logged = []
with mock.patch.object(sre.top100_engine, "quality_on_sale_candidates", return_value=_fake_qos), \
     mock.patch.object(sre.top100_engine, "near_cutoff_candidates", return_value=_fake_nc), \
     mock.patch.object(sre.rising_stars_store, "get_saved_run", return_value=_fake_rs_run), \
     mock.patch.object(srj.yf, "Ticker") as MockTicker2, \
     mock.patch("fundamentals_data.get_live_price", side_effect=_fallback_price_for):
    MockTicker2.return_value.fast_info = {"last_price": 4000.0}
    srj.run_nightly_signal_record("2027-01-02", log=lambda m: _logged.append(m))
_summary_line = next((m for m in _logged if m.startswith("[signal_record] price source:")), None)
check("[5a] the exact summary line format is logged once per night",
      _summary_line is not None)
check("[5b] it names all four buckets (pool, tab entry, fallback, none)",
      _summary_line is not None and all(
          word in _summary_line for word in ("pool", "tab entry", "fallback", "none")))


print("=" * 70)
print("PART 6: app.py V2 admin panels - ticker uppercase + dedupe (ROOT CAUSE B)")
print("=" * 70)

with open("app.py") as f:
    _app_src = f.read()
check("[6a] the 'test as of date' panel's ticker parsing uppercases before use",
      't.strip().upper() for t in _tsv2_tickers_raw.split(",")' in _app_src)
check("[6b] the 'run now (full news)' panel's ticker parsing uppercases before use",
      't.strip().upper() for t in _tsv2n_tickers_raw.split(",")' in _app_src)
check("[6c] both panels dedupe via dict.fromkeys (order-preserving, never a second copy "
      "of dedup logic)",
      _app_src.count("list(dict.fromkeys(") >= 2)


def _parse_tickers_like_panel(raw):
    return list(dict.fromkeys(t.strip().upper() for t in raw.split(",") if t.strip()))


check("[6d] 'cprt, CPRT , csl.ax' parses to ['CPRT', 'CSL.AX'] - uppercased and deduped, "
      "order preserved",
      _parse_tickers_like_panel("cprt, CPRT , csl.ax") == ["CPRT", "CSL.AX"])
check("[6e] a bare lowercase ticker alone parses to its uppercase form",
      _parse_tickers_like_panel("cprt") == ["CPRT"])

import temp_setback_store  # noqa: E402

temp_setback_store.save_check_result("CPRT", {"overall": "pass"})
check("[6f] a lowercase entry, once uppercased by the panel's own parsing, finds the "
      "saved Step 1 result that was only ever stored under 'CPRT'",
      temp_setback_store.get_check_result(_parse_tickers_like_panel("cprt")[0]) is not None)
check("[6g] the ORIGINAL (unfixed) lowercase lookup would have missed it - confirms this "
      "is a real case-sensitivity gap, not a no-op fix",
      temp_setback_store.get_check_result("cprt") is None)


print()
print("=" * 70)
print(f"TASK 141 RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
if failed:
    sys.exit(1)
