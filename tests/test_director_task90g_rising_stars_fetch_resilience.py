"""
TASK 90g (owner-directed, 12 Dec 2026) - the Rising Stars nightly
income_stmt fetch job (nightly_scan.run_rising_stars_job()) used to
STOP THE WHOLE NIGHT'S FETCH on the very first failed/empty income_
stmt response. Verified live 12 Dec 00:30 UTC: one ticker with no
Yahoo data (AHTS.OL) produced "fetched 0, cached 15, skipped 579 (579
fetch_failed), passed 15" - a single bad ticker silently stopped
fetching for every other candidate that night.

Fix:
  1. A single failed/empty income_stmt response now only skips THAT
     ticker - the loop keeps going to the next survivor. The run
     stops early only after RISING_STARS_INCOME_FETCH_CONSECUTIVE_
     ABORT_THRESHOLD (5) CONSECUTIVE failures in a row (any success
     resets the streak to 0) - the real "Yahoo is throttling us
     tonight" signal, same shape as nightly_scan.RATE_LIMIT_
     CONSECUTIVE_ABORT_THRESHOLD's existing circuit breaker.
  2. A ticker whose fetch failed/came back empty is remembered
     (rising_stars_store.record_income_fetch_failure()) and skipped
     on sight for RISING_STARS_EMPTY_FETCH_SKIP_DAYS (7) days -
     rising_stars_engine.income_fetch_recently_failed() - rather than
     re-trying (and burning a nightly fetch slot on) a ticker that
     already came back empty recently. A later SUCCESSFUL fetch
     clears the remembered failure.
  3. The stop reason and the consecutive-failure count are logged.

Tests: one empty ticker -> run continues; 5 consecutive failures ->
stops; empty ticker skipped next night (within 7 days).

Run: python3 tests/test_director_task90g_rising_stars_fetch_resilience.py
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task90g_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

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


import pandas as pd

import nightly_scan as ns
import rising_stars_engine as rse
import rising_stars_store as rss
import scan_store

_NOW = datetime(2026, 12, 12, 0, 31, tzinfo=timezone.utc)
_NOW_ISO = _NOW.isoformat()


# ======================================================================
# PART 1 - rising_stars_engine.income_fetch_recently_failed().
# ======================================================================
check("[1a] None failure entry -> False (never failed)",
      rse.income_fetch_recently_failed(None, now_iso=_NOW_ISO) is False)
check("[1b] failed 2 days ago -> True (within the 7-day skip window)",
      rse.income_fetch_recently_failed(
          {"ticker": "X", "failed_at": (_NOW - timedelta(days=2)).isoformat()},
          now_iso=_NOW_ISO) is True)
check("[1c] failed exactly at the 7-day boundary -> True (<=, inclusive)",
      rse.income_fetch_recently_failed(
          {"ticker": "X", "failed_at": (_NOW - timedelta(days=7)).isoformat()},
          now_iso=_NOW_ISO) is True)
check("[1d] failed 8 days ago -> False (the 7-day window has passed)",
      rse.income_fetch_recently_failed(
          {"ticker": "X", "failed_at": (_NOW - timedelta(days=8)).isoformat()},
          now_iso=_NOW_ISO) is False)
check("[1e] missing failed_at key -> False, never a crash",
      rse.income_fetch_recently_failed({"ticker": "X"}, now_iso=_NOW_ISO) is False)


# ======================================================================
# PART 2 - rising_stars_store record/get/clear_income_fetch_failure()
# round trip.
# ======================================================================
check("[2a] no failure recorded yet -> get_income_fetch_failure() is None",
      rss.get_income_fetch_failure("NEVERFAILED") is None)
rss.record_income_fetch_failure("FAILTICK", failed_at=_NOW_ISO)
_entry_2b = rss.get_income_fetch_failure("FAILTICK")
check("[2b] record then get round-trips ticker + failed_at",
      _entry_2b == {"ticker": "FAILTICK", "failed_at": _NOW_ISO})
_later_iso = (_NOW + timedelta(days=1)).isoformat()
rss.record_income_fetch_failure("FAILTICK", failed_at=_later_iso)
check("[2c] a second record_income_fetch_failure() call REPLACES the prior "
      "timestamp (latest only, never a history)",
      rss.get_income_fetch_failure("FAILTICK")["failed_at"] == _later_iso)
rss.clear_income_fetch_failure("FAILTICK")
check("[2d] clear_income_fetch_failure() removes the row entirely",
      rss.get_income_fetch_failure("FAILTICK") is None)
check("[2e] clearing a ticker that never failed is a safe no-op",
      rss.clear_income_fetch_failure("NEVERFAILED") is None)


# ======================================================================
# PART 3 - nightly_scan.run_rising_stars_job() integration.
# ======================================================================
_INCOME_DF_OK = pd.DataFrame(
    {"2026-06-30": [500.0, 225.0, 40.0], "2025-06-30": [400.0, 170.0, 20.0]},
    index=["Total Revenue", "Gross Profit", "Operating Income"],
)
_BALANCE_DF = pd.DataFrame(
    {"2026-06-30": [1000.0], "2025-06-30": [950.0], "2024-06-30": [900.0], "2023-06-30": [800.0]},
    index=["Ordinary Shares Number"],
)


def _make_ticker_cls(fail_tickers, called_log=None):
    """Builds a yf.Ticker stand-in whose .income_stmt is None for any
    ticker in `fail_tickers`, a real statement otherwise. `called_log`
    (if given) records every ticker instantiated, so a test can assert
    a specific ticker was never even attempted."""
    class _T:
        def __init__(self, ticker):
            if called_log is not None:
                called_log.append(ticker)
            self._ticker = ticker
            self.income_stmt = None if ticker in fail_tickers else _INCOME_DF_OK

        @property
        def balance_sheet(self):
            return _BALANCE_DF
    return _T


# --- 3a: a single failing ticker does NOT stop the whole night's run ---
scan_store.save_scan("S&P 500", [
    {"Ticker": t, "Long Score": 80.0, "Company Name": t, "Price": 10.0,
     "Intrinsic Value": 15.0, "Is Fund": False, "Average Volume": 1_000_000,
     "Quality": 4.0, "MOS %": 30.0, "Psychology": 3.0, "Discovery": 2.0}
    for t in ["G01", "G02", "G03"]
], source_label="test")
rss.save_snapshot([
    {"ticker": t, "revenue_growth": 0.3, "gross_margins": 0.5, "most_recent_quarter": "2026-09-30"}
    for t in ["G01", "G02", "G03"]
], as_of="2026-12-11")

_logs_3a = []
with mock.patch.object(ns.yf, "Ticker", side_effect=_make_ticker_cls({"G02"})), \
     mock.patch.object(ns.time, "sleep"):
    ns.run_rising_stars_job(log=_logs_3a.append, run_night="2026-12-11", now=_NOW)

check("[3a1] G01 (before the failure) was fetched and cached",
      rss.get_income_cache("G01") is not None)
check("[3a2] G03 (AFTER the failing G02) was STILL fetched and cached - "
      "a single failure no longer stops the run", rss.get_income_cache("G03") is not None)
check("[3a3] G02 itself has no income cache (its fetch genuinely failed)",
      rss.get_income_cache("G02") is None)
check("[3a4] G02's failure was remembered in rising_stars_income_fetch_failures",
      rss.get_income_fetch_failure("G02") is not None)
check("[3a5] the single failure was logged per-ticker, NOT as a whole-run stop",
      any("G02" in line and "skipping this ticker" in line for line in _logs_3a))
check("[3a6] no log line claims the whole run stopped for this single failure",
      not any("stopping tonight's fetch run" in line for line in _logs_3a))


# --- 3b: 5 CONSECUTIVE failures DOES stop the run early ---
_fail5 = ["H01", "H02", "H03", "H04", "H05"]
_ok_after = ["H06", "H07"]
scan_store.save_scan("S&P 500", [
    {"Ticker": t, "Long Score": 80.0, "Company Name": t, "Price": 10.0,
     "Intrinsic Value": 15.0, "Is Fund": False, "Average Volume": 1_000_000,
     "Quality": 4.0, "MOS %": 30.0, "Psychology": 3.0, "Discovery": 2.0}
    for t in _fail5 + _ok_after
], source_label="test")
rss.save_snapshot([
    {"ticker": t, "revenue_growth": 0.3, "gross_margins": 0.5, "most_recent_quarter": "2026-09-30"}
    for t in _fail5 + _ok_after
], as_of="2026-12-11")

_called_3b = []
_logs_3b = []
with mock.patch.object(ns.yf, "Ticker",
                        side_effect=_make_ticker_cls(set(_fail5), called_log=_called_3b)), \
     mock.patch.object(ns.time, "sleep"):
    ns.run_rising_stars_job(log=_logs_3b.append, run_night="2026-12-11", now=_NOW)

check("[3b1] all 5 consecutive-failure tickers were attempted",
      all(t in _called_3b for t in _fail5))
check("[3b2] H06/H07 (after the 5th consecutive failure) were NEVER even "
      "instantiated - the run stopped early",
      "H06" not in _called_3b and "H07" not in _called_3b)
check("[3b3] none of H06/H07 have an income cache",
      rss.get_income_cache("H06") is None and rss.get_income_cache("H07") is None)
check("[3b4] the stop was logged with the consecutive-failure count (5)",
      any("5 consecutive failures" in line and "stopping tonight's fetch run" in line
          for line in _logs_3b))
check("[3b5] all 5 failing tickers were remembered as failures",
      all(rss.get_income_fetch_failure(t) is not None for t in _fail5))


# --- 3c: a ticker remembered as recently-failed is skipped on sight ---
rss.record_income_fetch_failure("R01", failed_at=(_NOW - timedelta(days=2)).isoformat())
scan_store.save_scan("S&P 500", [
    {"Ticker": t, "Long Score": 80.0, "Company Name": t, "Price": 10.0,
     "Intrinsic Value": 15.0, "Is Fund": False, "Average Volume": 1_000_000,
     "Quality": 4.0, "MOS %": 30.0, "Psychology": 3.0, "Discovery": 2.0}
    for t in ["R01", "R02"]
], source_label="test")
rss.save_snapshot([
    {"ticker": t, "revenue_growth": 0.3, "gross_margins": 0.5, "most_recent_quarter": "2026-09-30"}
    for t in ["R01", "R02"]
], as_of="2026-12-11")

_called_3c = []
with mock.patch.object(ns.yf, "Ticker", side_effect=_make_ticker_cls(set(), called_log=_called_3c)), \
     mock.patch.object(ns.time, "sleep"):
    ns.run_rising_stars_job(log=print, run_night="2026-12-11", now=_NOW)

check("[3c1] R01 (recently failed 2 days ago) was never even instantiated - "
      "skipped on sight, not re-fetched", "R01" not in _called_3c)
check("[3c2] R02 (never failed) was fetched normally and cached",
      "R02" in _called_3c and rss.get_income_cache("R02") is not None)


# --- 3d: a successful fetch clears a STALE (>7 days old) failure row ---
# A failure recorded 10 days ago is past the skip window, so the ticker
# is attempted again (not skipped on sight) - its row should still be
# cleaned up once that attempt succeeds, rather than lingering forever.
rss.record_income_fetch_failure("S01", failed_at=(_NOW - timedelta(days=10)).isoformat())
scan_store.save_scan("S&P 500", [
    {"Ticker": "S01", "Long Score": 80.0, "Company Name": "S01", "Price": 10.0,
     "Intrinsic Value": 15.0, "Is Fund": False, "Average Volume": 1_000_000,
     "Quality": 4.0, "MOS %": 30.0, "Psychology": 3.0, "Discovery": 2.0},
], source_label="test")
rss.save_snapshot([
    {"ticker": "S01", "revenue_growth": 0.3, "gross_margins": 0.5, "most_recent_quarter": "2026-10-31"},
], as_of="2026-12-11")
check("[3d setup] S01 has a stale (10-day-old) failure row before this run",
      rss.get_income_fetch_failure("S01") is not None)
with mock.patch.object(ns.yf, "Ticker", side_effect=_make_ticker_cls(set())), \
     mock.patch.object(ns.time, "sleep"):
    ns.run_rising_stars_job(log=print, run_night="2026-12-11", now=_NOW)
check("[3d1] the stale failure is past its 7-day window, so S01 was attempted "
      "again, succeeded, and its remembered failure is now cleared",
      rss.get_income_fetch_failure("S01") is None)
check("[3d2] S01 now has a fresh income cache from the successful fetch",
      rss.get_income_cache("S01") is not None)


print(f"\nTASK 90g RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 90g (RISING STARS FETCH RESILIENCE) FIXTURES PASSED")
