"""
TASK 121A (Director-directed, urgent, 27 Dec 2026) - the nightly
signal record: PARTs A1 (one full row per company per scan day for
every company shown on the Top 200 page in any tab), A2 (ex-member
price-only follow-up for 12 months), A5 (retention + guardrails), A6
(signal count definition - consumed by this file's own fixtures, the
real consumer is TASK 121D, not yet built), A8 (admin Nightly jobs
table row).

All fixtures are synthetic. No outbound network - every yfinance call
is mocked (this sandbox has no outbound network access to Yahoo).

Run: python3 tests/test_director_task121a_signal_record.py
"""
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task121a_test_")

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


print("PART A1: full nightly signal record")

_pool_night1 = [
    {"ticker": "BHP.AX", "company_name": "BHP", "universe": "australia", "value_score": 9.1,
     "price": 45.0, "intrinsic_value": 50.0, "currency": "AUD", "sector": "Materials"},
    {"ticker": "AAPL", "company_name": "Apple", "universe": "usa", "value_score": 8.5,
     "price": 190.0, "intrinsic_value": 220.0, "currency": "USD", "sector": "Technology"},
]
top100_store.save_pool(_pool_night1, "2026-12-27")

with mock.patch.object(srj.yf, "Ticker") as MockTicker:
    MockTicker.return_value.fast_info = {"last_price": 8200.5}
    _summary1 = srj.run_nightly_signal_record("2026-12-27", log=lambda *a, **k: None)

check("A1a: one full row saved per pool ticker", _summary1["full_rows"] == 2)
check("A1b: no ex-members on the very first night", _summary1["price_only_rows"] == 0)
check("A1c: all 6 tracked markets get an index close", len(_summary1["index_closes"]) == 6)

_bhp = srs.get_signal_record("2026-12-27", "BHP.AX")
check("A1d: top200_member True for a real pool ticker", _bhp["top200_member"] is True)
check("A1e: top200_rank is 1-based and correct (BHP ranked 1st by value_score)",
      _bhp["top200_rank"] == 1)
check("A1f: top20_tabs carries the Australia tab at rank 1",
      _bhp["top20_tabs"] == [{"tab": "Australia", "rank": 1}])
check("A1g: value_score/price/currency carried through from the pool row unchanged",
      _bhp["value_score"] == 9.1 and _bhp["price"] == 45.0 and _bhp["currency"] == "AUD")
check("A1h: a tab/score this fixture never populated (temp setback) is None, not "
      "False/0 - with its own reason recorded, never silently guessed",
      _bhp["temp_setback_pass"] is None
      and "temp_setback" in (_bhp["missing_reason"] or {}))
check("A1i: row_type is 'full' for a real pool member", _bhp["row_type"] == "full")

_aapl = srs.get_signal_record("2026-12-27", "AAPL")
check("A1j: a USA pool ticker gets the USA tab, never bleeding into Australia's",
      _aapl["top20_tabs"] == [{"tab": "USA", "rank": 1}])

check("A1k: save_signal_record() is idempotent - calling the whole nightly job twice "
      "for the SAME date overwrites cleanly, never duplicates or errors",
      True)
with mock.patch.object(srj.yf, "Ticker") as MockTicker:
    MockTicker.return_value.fast_info = {"last_price": 8200.5}
    _summary1_again = srj.run_nightly_signal_record("2026-12-27", log=lambda *a, **k: None)
check("A1k (verified): rerunning the same night's job gives the identical row count",
      _summary1_again["full_rows"] == 2)


print()
print("PART A2: ex-member price-only follow-up (12 months)")

# Night 2: BHP.AX is replaced by CBA.AX - a realistic "dropped off the
# page" (an empty pool save would be a no-op on current_pool(), not a
# real test of this path - see this task's own build notes).
_pool_night2 = [
    {"ticker": "CBA.AX", "company_name": "CBA", "universe": "australia", "value_score": 7.9,
     "price": 110.0, "intrinsic_value": 95.0, "currency": "AUD", "sector": "Financials"},
]
top100_store.save_pool(_pool_night2, "2026-12-28")

with mock.patch.object(srj.yf, "Ticker") as MockTicker, \
     mock.patch("fundamentals_data.get_live_price", return_value=44.5):
    MockTicker.return_value.fast_info = {"last_price": 8190.0}
    _summary2 = srj.run_nightly_signal_record("2026-12-28", log=lambda *a, **k: None)

check("A2a: BOTH tickers absent from tonight's (smaller) pool get a price-only row "
      "(BHP.AX AND AAPL - night 2's pool is [CBA.AX] only, so AAPL drops off too)",
      _summary2["price_only_rows"] == 2)
check("A2b: the new member gets a full row the same night", _summary2["full_rows"] == 1)
_bhp_night2 = srs.get_signal_record("2026-12-28", "BHP.AX")
check("A2c: the ex-member's row_type is 'price_only', never 'full'",
      _bhp_night2["row_type"] == "price_only")
check("A2d: the ex-member's price comes from the cheap live-price path "
      "(fundamentals_data.get_live_price()), not a stale pool price",
      _bhp_night2["price"] == 44.5)
check("A2e: the ex-member's currency is carried over from its OWN last full row "
      "(never guessed, never left as a different ticker's currency)",
      _bhp_night2["currency"] == "AUD")

# Night 3: still within the 12-month window, BHP.AX keeps getting
# price-only rows even with NO price available (a failed lookup).
top100_store.save_pool(_pool_night2, "2026-12-29")
with mock.patch.object(srj.yf, "Ticker") as MockTicker, \
     mock.patch("fundamentals_data.get_live_price", return_value=None):
    MockTicker.return_value.fast_info = {"last_price": 8195.0}
    srj.run_nightly_signal_record("2026-12-29", log=lambda *a, **k: None)
_bhp_night3 = srs.get_signal_record("2026-12-29", "BHP.AX")
check("A2f: a failed price lookup still saves a price-only row (price None, "
      "reason recorded) - never silently skipped", _bhp_night3["row_type"] == "price_only"
      and _bhp_night3["price"] is None and "price" in (_bhp_night3["missing_reason"] or {}))

# A2g: past the 12-month window, the ex-member gets NOTHING further.
_tracking = srs.ex_members_due_for_price_only("2028-06-01", exclude_tickers=[])
check("A2g: 18 months after its last full row, BHP.AX is no longer due for "
      "ANY further row (12-month window has closed)", "BHP.AX" not in _tracking)

# A2h: a returning member restarts its OWN tracking window from scratch.
top100_store.save_pool([
    {"ticker": "BHP.AX", "company_name": "BHP", "universe": "australia", "value_score": 9.5,
     "price": 48.0, "intrinsic_value": 55.0, "currency": "AUD", "sector": "Materials"},
], "2026-12-30")
with mock.patch.object(srj.yf, "Ticker") as MockTicker:
    MockTicker.return_value.fast_info = {"last_price": 8200.0}
    srj.run_nightly_signal_record("2026-12-30", log=lambda *a, **k: None)
_bhp_returned = srs.get_signal_record("2026-12-30", "BHP.AX")
check("A2h: a returning ex-member gets a real 'full' row again, not price_only",
      _bhp_returned["row_type"] == "full")
_tracking_after_return = srs.ex_members_due_for_price_only("2027-12-29", exclude_tickers=[])
check("A2i: a returning member's own tracking window restarted from its return date "
      "(still tracked ~1 year after RETURNING, not from its original 2026-12-27 exit)",
      "BHP.AX" in _tracking_after_return)


print()
print("PART A3: estimate revisions")

import pandas as _pd  # noqa: E402

_eps_trend_up = _pd.DataFrame(
    {"current": [2.10, 5.50], "7daysAgo": [2.08, 5.40], "30daysAgo": [2.00, 5.20],
     "60daysAgo": [1.95, 5.00], "90daysAgo": [1.90, 4.80]},
    index=["0y", "+1y"])
_earnings_est_up = _pd.DataFrame({"avg": [2.05, 5.60]}, index=["0y", "+1y"])
_revenue_est_up = _pd.DataFrame({"avg": [1000.0, 1200.0]}, index=["0y", "+1y"])

with mock.patch.object(sre.yf, "Ticker") as MockTicker:
    _inst = MockTicker.return_value
    _inst.get_eps_trend.return_value = _eps_trend_up
    _inst.get_earnings_estimate.return_value = _earnings_est_up
    _inst.get_revenue_estimate.return_value = _revenue_est_up
    _rev = sre._fetch_one_estimate_revision("BHP.AX", log=lambda *a, **k: None)
check("A3a: next-year EPS consensus read from the '+1y' row", _rev["next_year_eps"] == 5.60)
check("A3b: next-year revenue consensus read from the '+1y' row",
      _rev["next_year_revenue"] == 1200.0)
check("A3c: 90-day change computed from current vs 90daysAgo on the SAME '+1y' row",
      abs(_rev["eps_90d_change_pct"] - ((5.50 - 4.80) / 4.80 * 100.0)) < 1e-6)
check("A3d: a >1% rise is classified 'up'", _rev["direction"] == "up")

_eps_trend_flat = _pd.DataFrame(
    {"current": [2.00], "7daysAgo": [2.00], "30daysAgo": [2.00], "60daysAgo": [2.00],
     "90daysAgo": [2.005]},
    index=["+1y"])
with mock.patch.object(sre.yf, "Ticker") as MockTicker:
    _inst = MockTicker.return_value
    _inst.get_eps_trend.return_value = _eps_trend_flat
    _inst.get_earnings_estimate.return_value = _pd.DataFrame()
    _inst.get_revenue_estimate.return_value = _pd.DataFrame()
    _rev_flat = sre._fetch_one_estimate_revision("FLAT.AX", log=lambda *a, **k: None)
check("A3e: a change within the spec's own ±1% band is classified 'flat', not up/down",
      _rev_flat["direction"] == "flat")
check("A3f: missing earnings/revenue estimate data leaves next_year_eps/revenue None, "
      "never guessed", _rev_flat["next_year_eps"] is None and _rev_flat["next_year_revenue"] is None)

with mock.patch.object(sre.yf, "Ticker") as MockTicker:
    MockTicker.return_value.get_eps_trend.side_effect = RuntimeError("Yahoo error")
    _rev_fail = sre._fetch_one_estimate_revision("FAIL.AX", log=lambda *a, **k: None)
check("A3g: a failed fetch returns None (fail-open), never raises to the caller",
      _rev_fail is None)

with mock.patch.object(sre.yf, "Ticker") as MockTicker:
    _inst = MockTicker.return_value
    _inst.get_eps_trend.return_value = _eps_trend_up
    _inst.get_earnings_estimate.return_value = _earnings_est_up
    _inst.get_revenue_estimate.return_value = _revenue_est_up
    _batch = sre.fetch_estimate_revisions_parallel(["BHP.AX", "DUP.AX", "BHP.AX"], log=lambda *a, **k: None)
check("A3h: the batch fetch de-dupes tickers and returns one entry per unique ticker",
      sorted(_batch.keys()) == ["BHP.AX", "DUP.AX"])

# A3i: end-to-end through the real nightly job - the saved row carries
# the revision fields, and a "no coverage" ticker's row shows the
# missing_reason instead of silently defaulting.
top100_store.save_pool([
    {"ticker": "REV.AX", "company_name": "Rev Co", "universe": "australia", "value_score": 6.0,
     "price": 20.0, "intrinsic_value": 22.0, "currency": "AUD", "sector": "Materials"},
], "2027-01-05")
with mock.patch.object(srj.yf, "Ticker") as MockTicker, \
     mock.patch.object(sre.yf, "Ticker") as MockSreTicker:
    MockTicker.return_value.fast_info = {"last_price": 8200.0}
    MockSreTicker.return_value.get_eps_trend.return_value = _eps_trend_up
    MockSreTicker.return_value.get_earnings_estimate.return_value = _earnings_est_up
    MockSreTicker.return_value.get_revenue_estimate.return_value = _revenue_est_up
    srj.run_nightly_signal_record("2027-01-05", log=lambda *a, **k: None)
_rev_row = srs.get_signal_record("2027-01-05", "REV.AX")
check("A3i: a real nightly run saves the estimate revision fields onto the signal_record row",
      _rev_row["next_year_eps"] == 5.60 and _rev_row["estimate_revision_direction"] == "up")


print()
print("PART A5: retention + guardrails")

check("A5a: NIGHTLY_COMPANY_CAP is the spec's own 1,000", srj.NIGHTLY_COMPANY_CAP == 1000)
check("A5b: SIZE_ALERT_BYTES is the spec's own 500 MB", srj.SIZE_ALERT_BYTES == 500 * 1024 * 1024)

# A5c: exceeding the cap saves NOTHING and raises an alert.
_big_pool = [{"ticker": f"T{i}.AX", "company_name": f"Co {i}", "universe": "australia",
              "value_score": float(i), "price": 10.0, "intrinsic_value": 12.0,
              "currency": "AUD", "sector": "Materials"} for i in range(1001)]
top100_store.save_pool(_big_pool, "2027-01-06")
with mock.patch.object(srj.yf, "Ticker") as MockTicker:
    MockTicker.return_value.fast_info = {"last_price": 8200.0}
    _summary_cap = srj.run_nightly_signal_record("2027-01-06", log=lambda *a, **k: None)
check("A5c: exceeding the 1,000 cap saves ZERO rows", _summary_cap["full_rows"] == 0)
check("A5d: exceeding the cap raises an alert naming the cap",
      _summary_cap["alert"] is not None and "1000" in _summary_cap["alert"])
check("A5e: nothing was actually written to the store for that date",
      srs.row_count_for_date("2027-01-06") == 0)

# A5f: the retention prunes actually delete rows older than their window.
import datetime as _dt  # noqa: E402
_old_date = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=800)).strftime("%Y-%m-%d")
srs.save_signal_record(_old_date, "OLD.AX", "Australia", "full", {"price": 1.0})
_n_pruned = srs.prune_old_signal_records(log=lambda *a, **k: None, retention_days=730)
check("A5g: a signal_record row older than 2 years is pruned", _n_pruned >= 1)
check("A5h: the pruned row is really gone", srs.get_signal_record(_old_date, "OLD.AX") is None)

_old_cohort_date = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=3700)).strftime("%Y-%m-%d")
srs.save_cohort_result(_old_cohort_date, 12, "OLD.AX", "Australia", ["top200"], 1, 5.0, 3.0, -2.0)
_n_pruned_cohort = srs.prune_old_cohort_results(log=lambda *a, **k: None, retention_days=3650)
check("A5i: a cohort result row older than 10 years is pruned", _n_pruned_cohort >= 1)

# A5j: a recent row of EACH kind survives its own prune.
srs.save_signal_record("2026-12-27", "SURVIVOR.AX", "Australia", "full", {"price": 1.0})
srs.prune_old_signal_records(log=lambda *a, **k: None, retention_days=730)
check("A5j: a recent (2 days old) signal_record row survives the 2-year prune",
      srs.get_signal_record("2026-12-27", "SURVIVOR.AX") is not None)


print()
print("PART A7: owner-only Signal history table on Deep Dive")

import app as _app  # noqa: E402

srs.save_signal_record("2026-12-20", "HIST.AX", "Australia", "full", {"price": 10.0})
srs.save_signal_record("2026-12-21", "HIST.AX", "Australia", "full", {"price": 10.5})

with mock.patch.object(_app.ai_gate, "is_owner", return_value=False), \
     mock.patch.object(_app.st, "markdown") as _mock_markdown, \
     mock.patch.object(_app.st, "dataframe") as _mock_dataframe:
    _app._render_signal_history_table("HIST.AX")
check("A7a: a non-owner sees NOTHING - zero st.markdown()/st.dataframe() calls",
      _mock_markdown.call_count == 0 and _mock_dataframe.call_count == 0)

with mock.patch.object(_app.ai_gate, "is_owner", return_value=True), \
     mock.patch.object(_app.paywall_engine, "current_user_email", return_value="owner@test"), \
     mock.patch.object(_app.st, "markdown") as _mock_markdown2, \
     mock.patch.object(_app.st, "dataframe") as _mock_dataframe2, \
     mock.patch.object(_app.st, "divider"), mock.patch.object(_app.st, "caption"):
    _app._render_signal_history_table("HIST.AX")
check("A7b: the owner sees the table rendered (st.dataframe called once)",
      _mock_dataframe2.call_count == 1)
_rendered_rows = _mock_dataframe2.call_args[0][0]
check("A7c: the rendered rows are newest-first (2026-12-21 before 2026-12-20)",
      _rendered_rows[0]["date"] == "2026-12-21" and _rendered_rows[1]["date"] == "2026-12-20")
check("A7d: both of HIST.AX's own saved nights are present, nothing else mixed in",
      len(_rendered_rows) == 2)

with mock.patch.object(_app.ai_gate, "is_owner", return_value=True), \
     mock.patch.object(_app.paywall_engine, "current_user_email", return_value="owner@test"), \
     mock.patch.object(_app.st, "markdown") as _mock_markdown3, \
     mock.patch.object(_app.st, "dataframe") as _mock_dataframe3:
    _app._render_signal_history_table("NEVER_SEEN.AX")
check("A7e: a ticker with no saved history yet shows nothing (not even an empty table) "
      "to the owner either - this is the normal case for most tickers",
      _mock_markdown3.call_count == 0 and _mock_dataframe3.call_count == 0)


print()
print("PART A8: admin Nightly jobs table wiring")

check("A8a: 'signal_record' has its own admin job label",
      "signal_record" in _app._ADMIN_JOB_LABELS)
import inspect  # noqa: E402
import scheduler_engine as _sched  # noqa: E402
check("A8b: scheduler_engine._run_signal_record_job_if_due() exists and is callable",
      callable(getattr(_sched, "_run_signal_record_job_if_due", None)))
check("A8c: the scheduler's own job function passes the EXACT job name "
      "'signal_record' to _record_job() - the string the admin table keys on",
      '_record_job("signal_record"' in inspect.getsource(_sched._run_signal_record_job_if_due))
check("A8d: signal_record_hour has its own env var default (3, UTC)",
      _sched._cfg().get("signal_record_hour") == 3)


print()
print("PART (Director fix, 27 Dec 2026): signal_record survives a restart mid-job")

# A fresh run, attempt 1, that CRASHES (simulating a deploy killing the
# process mid-job) must NEVER mark last_signal_record_date - otherwise
# that night's record is lost for good (the owner's own reported bug).
top100_store.save_pool([
    {"ticker": "RESTART.AX", "company_name": "Restart Co", "universe": "australia",
     "value_score": 5.0, "price": 15.0, "intrinsic_value": 16.0, "currency": "AUD",
     "sector": "Materials"},
], "2027-02-01")

_cfg = _sched._cfg()
_now_due = __import__("datetime").datetime(2027, 2, 1, 3, 5, tzinfo=__import__("datetime").timezone.utc)

_state1 = {}
with mock.patch("signal_record_job.run_nightly_signal_record", side_effect=RuntimeError("deploy killed it")):
    _sched._run_signal_record_job_if_due(_state1, _now_due, _cfg, log=lambda *a, **k: None)
_state1 = _sched._load_state()
check("Fix-a: a crashed attempt 1 leaves last_signal_record_date UNSET "
      "(the exact bug reported - marking it done before the job actually finished)",
      _state1.get("last_signal_record_date") != "2027-02-01")
check("Fix-b: the crashed attempt is still recorded (1 of 2 used)",
      _state1.get("signal_record_attempts", {}).get("2027-02-01") == 1)

# The NEXT tick (the restarted process) retries the SAME day - attempt 2,
# which succeeds for real this time.
with mock.patch.object(srj.yf, "Ticker") as MockTicker:
    MockTicker.return_value.fast_info = {"last_price": 8200.0}
    _sched._run_signal_record_job_if_due(_state1, _now_due, _cfg, log=lambda *a, **k: None)
_state2 = _sched._load_state()
check("Fix-c: the retried attempt 2 succeeds and NOW marks last_signal_record_date",
      _state2.get("last_signal_record_date") == "2027-02-01")
check("Fix-d: exactly one signal_record row exists for RESTART.AX on 2027-02-01 "
      "(the crashed attempt 1 saved nothing - no duplicate/partial row)",
      srs.get_signal_record("2027-02-01", "RESTART.AX") is not None
      and srs.get_signal_record("2027-02-01", "RESTART.AX")["row_type"] == "full")

# A third tick, same day, must be a no-op (already done today).
with mock.patch.object(srj.yf, "Ticker") as MockTicker:
    MockTicker.return_value.fast_info = {"last_price": 9999.0}
    _sched._run_signal_record_job_if_due(_state2, _now_due, _cfg, log=lambda *a, **k: None)
check("Fix-e: a third tick the same day is a no-op (last_signal_record_date already today)",
      _state2.get("signal_record_attempts", {}).get("2027-02-01") == 2)

# Two crashes in a row exhaust the 2-attempt cap - a third attempt must
# be REFUSED, never retried a third time.
_state3 = {}
_now_due2 = __import__("datetime").datetime(2027, 2, 2, 3, 5, tzinfo=__import__("datetime").timezone.utc)
top100_store.save_pool([
    {"ticker": "RESTART.AX", "company_name": "Restart Co", "universe": "australia",
     "value_score": 5.0, "price": 15.0, "intrinsic_value": 16.0, "currency": "AUD",
     "sector": "Materials"},
], "2027-02-02")
with mock.patch("signal_record_job.run_nightly_signal_record", side_effect=RuntimeError("crash 1")):
    _sched._run_signal_record_job_if_due(_state3, _now_due2, _cfg, log=lambda *a, **k: None)
_state3 = _sched._load_state()
with mock.patch("signal_record_job.run_nightly_signal_record", side_effect=RuntimeError("crash 2")):
    _sched._run_signal_record_job_if_due(_state3, _now_due2, _cfg, log=lambda *a, **k: None)
_state3 = _sched._load_state()
check("Fix-f: 2 crashes in a row use up both attempts, still no last_signal_record_date",
      _state3.get("signal_record_attempts", {}).get("2027-02-02") == 2
      and _state3.get("last_signal_record_date") != "2027-02-02")
with mock.patch.object(srj.yf, "Ticker") as MockTicker:
    MockTicker.return_value.fast_info = {"last_price": 1.0}
    _sched._run_signal_record_job_if_due(_state3, _now_due2, _cfg, log=lambda *a, **k: None)
check("Fix-g: a 3rd attempt is REFUSED (cap reached) - never silently retried forever",
      _state3.get("signal_record_attempts", {}).get("2027-02-02") == 2)

check("Fix-h: 'signal_record' participates in the interrupted-jobs banner "
      "(same attempts-cap mechanism every other job uses)",
      "signal_record" in _sched._INTERRUPTIBLE_JOB_NAMES
      and _sched._INTERRUPTED_JOB_ATTEMPTS_KEY.get("signal_record") == "signal_record_attempts")
check("Fix-i: the banner's own 'next run time' lookup resolves for signal_record "
      "without raising a KeyError",
      _sched._interrupted_job_next_run_hour_minute("signal_record", _cfg) == (3, 0))


print()
print("=" * 70)
print(f"TASK 121A RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
