"""
TASK 105C (Director-directed, 24 Dec 2026) - stale commodity prices.

Live evidence: Thermal coal (MTF=F) kept showing its last known price/
1-month/1-year figures as current after its futures ticker stopped
updating, with only the price-vs-producers chart's own gap hinting
anything was wrong. Fix: commodities_engine.price_stats() treats a
latest price more than COMMODITIES_STALE_PRICE_DAYS (10) days old as
not available at all - no 1-month/1-year/range figures, a "Price not
available (last price <date>)" reason instead - checked in ONE place
so the public page, the AI refresh context (build_refresh_context()
calls price_stats() directly) and the admin "Check prices" panel
(app.py's _run_commodities_admin_price_check()) all agree.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task105c_stale_prices.py
"""
import datetime
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task105c_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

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


KEY = "gold"
NOW = datetime.datetime(2026, 12, 24, 12, 0, tzinfo=datetime.timezone.utc)


def _seed(latest_date, n_weeks=60, weekly_last=100.0):
    weekly_dates = [
        (datetime.date(2025, 1, 5) + datetime.timedelta(weeks=i)).isoformat()
        for i in range(n_weeks)
    ]
    weekly_prices = [90.0 + i * 0.1 for i in range(n_weeks)]
    weekly_prices[-1] = weekly_last
    store.save_prices(KEY, "GC=F", False, weekly_dates, weekly_prices,
                       latest_date, weekly_last, error=None)


# ======================================================================
# PART 1: price_age_days() / price_stats() staleness threshold.
# ======================================================================
print("PART 1: price_stats() staleness threshold")

_date_11d = (NOW.date() - datetime.timedelta(days=11)).isoformat()
_seed(_date_11d)
_stats_11d = ce.price_stats(KEY, now=NOW)
check("[1a] 11 days old -> not available", _stats_11d["available"] is False)
check("[1b] 11 days old -> reason is 'stale'", _stats_11d.get("reason") == "stale")
check("[1c] 11 days old -> last_price_date is the real saved date", _stats_11d.get("last_price_date") == _date_11d)
check("[1d] 11 days old -> no m1_pct leaks into the result", "m1_pct" not in _stats_11d)
check("[1e] 11 days old -> no y1_pct leaks into the result", "y1_pct" not in _stats_11d)
check("[1f] 11 days old -> no range_position_pct leaks into the result",
      "range_position_pct" not in _stats_11d)

_date_9d = (NOW.date() - datetime.timedelta(days=9)).isoformat()
_seed(_date_9d)
_stats_9d = ce.price_stats(KEY, now=NOW)
check("[1g] 9 days old -> available (shows normally)", _stats_9d["available"] is True)
check("[1h] 9 days old -> has a real m1_pct", "m1_pct" in _stats_9d)
check("[1i] 9 days old -> latest_price is the real saved price", _stats_9d["latest_price"] == 100.0)

_date_10d = (NOW.date() - datetime.timedelta(days=10)).isoformat()
_seed(_date_10d)
_stats_10d = ce.price_stats(KEY, now=NOW)
check("[1j] exactly 10 days old -> still available (threshold is 'more than 10')",
      _stats_10d["available"] is True)

print("\nPART 2: weekend/holiday gaps under 10 days")

for _gap_days, _label in ((2, "a weekend gap"), (4, "a long weekend/holiday gap"), (1, "a single missed day")):
    _d = (NOW.date() - datetime.timedelta(days=_gap_days)).isoformat()
    _seed(_d)
    _s = ce.price_stats(KEY, now=NOW)
    check(f"[2] {_label} ({_gap_days}d) shows normally, not stale", _s["available"] is True)

print("\nPART 3: AI refresh context gets no price for a stale commodity")

_seed(_date_11d)
_ctx = ce.build_refresh_context(KEY, now=NOW)
check("[3a] build_refresh_context() still returns a context (AI may still discuss drivers/headlines)",
      _ctx is not None)
check("[3b] the context's own stats are unavailable, same as any other 'Price not available' case",
      _ctx["stats"]["available"] is False)
check("[3c] the context's stats carry the stale reason, not a generic one",
      _ctx["stats"].get("reason") == "stale")

print("\nPART 4: no price ever on file (distinct from stale - the ORIGINAL 'Price not available' case)")

store.save_prices("copper", None, False, [], [], None, None, error="No ticker configured")
_stats_none = ce.price_stats("copper", now=NOW)
check("[4a] never-fetched/error commodity -> not available", _stats_none["available"] is False)
check("[4b] never-fetched/error commodity -> reason is the plain generic string, not 'stale'",
      _stats_none.get("reason") == "Price not available")
check("[4c] never-fetched/error commodity -> no last_price_date field at all", "last_price_date" not in _stats_none)

print("\nPART 5: admin 'Check prices' panel marks stale commodities")

import app as _app

# TASK 116 fix round (26 Dec 2026): _run_commodities_admin_price_check()
# has no `now` parameter of its own - it reads commodities_engine.
# price_age_days() with NO override, which defaults to the REAL current
# UTC clock, never this test's own fixed simulated `NOW` (2026-12-24,
# used only by PART 1-4's own explicit `now=NOW` calls into price_
# stats()). Seeding PART 5's own dates off `NOW` therefore drifts stale
# as real wall-clock time moves past 2026-12-24 - exactly the "stale
# hardcoded assumption" pattern this engagement has hit before (see
# TASK 111/105E/115's own fix history) - fixed here the same way: a
# dynamic base (the REAL current time), not a hardcoded constant.
_real_now = datetime.datetime.now(datetime.timezone.utc)
_date_11d_real = (_real_now.date() - datetime.timedelta(days=11)).isoformat()
_date_9d_real = (_real_now.date() - datetime.timedelta(days=9)).isoformat()

_seed(_date_11d_real)
_result = _app._run_commodities_admin_price_check()
_gold_row = next(r for r in _result["rows"] if r["key"] == KEY)
check("[5a] stale commodity's own row is flagged stale=True", _gold_row["stale"] is True)
check("[5b] stale commodity's own row still carries the real latest_date", _gold_row["latest_date"] == _date_11d_real)
check("[5c] stale commodity's own gap text names the last price date", _date_11d_real in (_gold_row.get("gap") or ""))

_seed(_date_9d_real)
_result_fresh = _app._run_commodities_admin_price_check()
_gold_row_fresh = next(r for r in _result_fresh["rows"] if r["key"] == KEY)
check("[5d] fresh commodity's own row is NOT flagged stale", _gold_row_fresh["stale"] is False)
check("[5e] fresh commodity's own row has no gap", _gold_row_fresh.get("gap") is None)

print(f"\nTASK 105C stale-prices RESULTS: {passed} passed, {failed} failed")
if failed:
    raise SystemExit(1)
print("\nALL TASK 105C stale-prices FIXTURES PASSED")
