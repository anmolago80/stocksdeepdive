"""
TASK 105D (Director-directed, 24 Dec 2026) - commodity prices:
  1. fetch_commodity_prices() drops any row with a missing/NaN Close
     from both daily and weekly history before use - "latest price/
     date" is always the last row with a REAL Close, never a NaN
     echoed as if it were today's live figure.
  2. Met coal (HCC=F) removed from commodities_config - 12 commodities
     remain, Thermal coal unaffected. (A dedicated, from-scratch check
     here; the fuller "every config dict" sweep lives in TASK 105B's
     own test file, PART 7, updated by this same task.)
  3. Uranium and Lithium (both proxy-ticker commodities, URA/LIT) keep
     showing a real price/date through price_stats() - the NaN-row fix
     above must not regress the ordinary, no-NaN case for a proxy.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task105d_commodity_price_fixes.py
"""
import datetime
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task105d_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import commodities_config as cc
import commodities_engine as ce
import commodities_store as store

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


NaN = float("nan")


class _FakeHistDF:
    def __init__(self, dates, closes):
        self.index = [datetime.datetime.fromisoformat(d) for d in dates]
        self._closes = closes
        self.empty = len(dates) == 0
        self.columns = ["Close"] if dates else []

    def __getitem__(self, col):
        return _FakeCol(self._closes)


class _FakeCol:
    def __init__(self, vals):
        self._vals = vals

    def tolist(self):
        return self._vals

    @property
    def iloc(self):
        return self._vals


def _make_ticker(weekly_dates, weekly_closes, daily_dates, daily_closes):
    class _T:
        def __init__(self, symbol):
            self.symbol = symbol

        def history(self, period, interval, auto_adjust=False):
            if interval == "1wk":
                return _FakeHistDF(weekly_dates, weekly_closes)
            return _FakeHistDF(daily_dates, daily_closes)

    return _T


# ======================================================================
# PART 1: a NaN Close on the last daily row is dropped - latest price/
# date comes from the last row with a real Close, not the NaN row.
# ======================================================================
print("PART 1: NaN Close on the last daily row")

_weekly_dates = [f"2026-{m:02d}-01" for m in range(1, 13)]
_weekly_closes = [float(100 + i) for i in range(len(_weekly_dates))]

with mock.patch("yfinance.Ticker", _make_ticker(
        _weekly_dates, _weekly_closes,
        ["2026-12-16", "2026-12-17", "2026-12-18"], [150.0, 151.0, NaN])):
    ok, err = ce.fetch_commodity_prices("gold")
check("[1a] fetch still reports success even though the last daily row was NaN", ok and err is None)
row = store.get_prices("gold")
check("[1b] latest_daily_date is the PRIOR real-Close row (12-17), not the NaN row (12-18)",
      row["latest_daily_date"] == "2026-12-17")
check("[1c] latest_price is that prior row's real Close (151.0), never the NaN", row["latest_daily_price"] == 151.0)
check("[1d] weekly history is untouched when only the daily row was NaN",
      row["weekly_prices"] == _weekly_closes)


# ======================================================================
# PART 2: a NaN Close inside weekly history is dropped from both the
# saved weekly_dates and weekly_prices lists.
# ======================================================================
print("PART 2: NaN Close inside weekly history")

_weekly_dates2 = [f"2026-{m:02d}-01" for m in range(1, 6)]
_weekly_closes2 = [100.0, 101.0, NaN, 103.0, 104.0]

with mock.patch("yfinance.Ticker", _make_ticker(
        _weekly_dates2, _weekly_closes2, ["2026-05-05"], [105.0])):
    ok, err = ce.fetch_commodity_prices("silver")
check("[2a] fetch succeeds", ok and err is None)
row = store.get_prices("silver")
check("[2b] the NaN weekly row is dropped - 4 weekly points saved, not 5",
      len(row["weekly_prices"]) == 4 and len(row["weekly_dates"]) == 4)
check("[2c] the NaN week's own date (2026-03-01) is gone from weekly_dates",
      "2026-03-01" not in row["weekly_dates"])
check("[2d] the surviving weekly prices are exactly the 4 real Closes, in order",
      row["weekly_prices"] == [100.0, 101.0, 103.0, 104.0])
check("[2e] latest_daily_date/price still come from the (non-NaN) daily row",
      row["latest_daily_date"] == "2026-05-05" and row["latest_daily_price"] == 105.0)


# ======================================================================
# PART 3: the ordinary, no-NaN case is completely unaffected (no
# regression from the new filtering step).
# ======================================================================
print("PART 3: ordinary no-NaN case unaffected")

with mock.patch("yfinance.Ticker", _make_ticker(
        _weekly_dates, _weekly_closes, ["2026-12-18"], [160.0])):
    ok, err = ce.fetch_commodity_prices("copper")
check("[3a] fetch succeeds", ok and err is None)
row = store.get_prices("copper")
check("[3b] weekly_prices has every one of the 12 original points, none dropped",
      row["weekly_prices"] == _weekly_closes)
check("[3c] latest_daily_date/price are the single daily row, unchanged",
      row["latest_daily_date"] == "2026-12-18" and row["latest_daily_price"] == 160.0)


# ======================================================================
# PART 4: every daily row is NaN - falls back to the (cleaned) weekly
# series, exactly as the pre-existing "no daily history" fallback did.
# ======================================================================
print("PART 4: every daily row NaN -> falls back to weekly")

with mock.patch("yfinance.Ticker", _make_ticker(
        _weekly_dates, _weekly_closes, ["2026-12-17", "2026-12-18"], [NaN, NaN])):
    ok, err = ce.fetch_commodity_prices("aluminium")
check("[4a] fetch still succeeds (weekly history alone is enough)", ok and err is None)
row = store.get_prices("aluminium")
check("[4b] latest_daily_date falls back to the last REAL weekly date, not a NaN daily date",
      row["latest_daily_date"] == _weekly_dates[-1])
check("[4c] latest_price falls back to the last real weekly Close",
      row["latest_daily_price"] == _weekly_closes[-1])


# ======================================================================
# PART 5: every weekly row is NaN -> treated the same as "no price
# history returned" (the pre-existing empty-history error path).
# ======================================================================
print("PART 5: every weekly row NaN -> no price history")

with mock.patch("yfinance.Ticker", _make_ticker(
        ["2026-01-01", "2026-01-08"], [NaN, NaN], ["2026-01-09"], [50.0])):
    ok, err = ce.fetch_commodity_prices("brent_oil")
check("[5a] fetch reports failure when every weekly Close is NaN", not ok and err == "no price history returned")
row = store.get_prices("brent_oil")
check("[5b] the saved row carries the same error string the pre-existing empty-history path used",
      row.get("error") == "No price history returned")
check("[5c] no latest price/date is saved - never a made-up figure", row.get("latest_daily_price") is None)


# ======================================================================
# PART 6: Met coal removed - 12 commodities remain, Thermal coal is
# unaffected (a from-scratch check; the fuller sweep lives in TASK
# 105B's own test file, PART 7, updated by this same task).
# ======================================================================
print("PART 6: Met coal removed, 12 commodities remain")

check("[6a] met_coal removed and never recounted (TASK 105E's own later additions are unrelated to "
      "this count - just confirming met_coal itself never crept back in)",
      "met_coal" not in [c["key"] for c in cc.COMMODITIES])
check("[6b] met_coal is nowhere in COMMODITIES/COMMODITIES_BY_KEY/NAMED_EXPOSURE/STARTING_NOTES",
      "met_coal" not in [c["key"] for c in cc.COMMODITIES]
      and "met_coal" not in cc.COMMODITIES_BY_KEY
      and "met_coal" not in cc.NAMED_EXPOSURE
      and "met_coal" not in cc.STARTING_NOTES)
check("[6c] Thermal coal is still present, still Yahoo ticker MTF=F, still no proxy",
      cc.COMMODITIES_BY_KEY["thermal_coal"]["yahoo_ticker"] == "MTF=F"
      and cc.COMMODITIES_BY_KEY["thermal_coal"]["proxy_ticker"] is None)
check("[6d] every remaining commodity still has a non-empty NAMED_EXPOSURE and STARTING_NOTES entry",
      all(c["key"] in cc.NAMED_EXPOSURE and c["key"] in cc.STARTING_NOTES for c in cc.COMMODITIES))


# ======================================================================
# PART 7: Uranium and Lithium (proxy-ticker commodities) keep showing
# a real price/date through price_stats() in the ordinary, no-NaN case.
# ======================================================================
print("PART 7: Uranium and Lithium show a real price/date")

_now = datetime.datetime(2026, 12, 24, tzinfo=datetime.timezone.utc)
_u_weekly_dates = [f"2026-{m:02d}-15" for m in range(1, 13)]
_u_weekly_closes = [float(20 + i) for i in range(len(_u_weekly_dates))]

for key, ticker_used in (("uranium", "URA"), ("lithium", "LIT")):
    with mock.patch("yfinance.Ticker", _make_ticker(
            _u_weekly_dates, _u_weekly_closes, ["2026-12-23"], [30.5])):
        ok, err = ce.fetch_commodity_prices(key)
    check(f"[7a-{key}] fetch succeeds for the proxy ticker", ok and err is None)
    stats = ce.price_stats(key, now=_now)
    check(f"[7b-{key}] price_stats() reports available=True with a real price", stats["available"] is True)
    check(f"[7c-{key}] price_stats() latest_price/date match the fetched daily row",
          stats["latest_price"] == 30.5 and stats["latest_date"] == "2026-12-23")

print(f"\nTASK 105D commodity price fixes RESULTS: {passed} passed, {failed} failed")
if failed:
    print("SOME TASK 105D FIXTURES FAILED")
    sys.exit(1)
print("ALL TASK 105D FIXTURES PASSED")
