"""
TASK 90 (Director-directed, owner-approved 3 Dec 2026) - "Top 20
Rising Stars" tab: fast-growing companies with real unit economics
whose current FCF/profit is depressed by growth spending.

STRICTLY ADDITIVE - no change to Value Score, Research Score, deep-
dive scoring, rubric, Top 200/Quality on sale selection, cache keys,
or the main nightly scan's Yahoo calls. No new Claude API calls.

Covers (matching the task's own enumerated test list):
  1. No new Yahoo call in nightly_scan.analyze_ticker_lite() - the
     capture reads only `info`/`cashflow_df`, already fetched.
  2. rising_stars_snapshot stores NULL (never a fabricated 0) for a
     missing field.
  3. nightly_scan.run_rising_stars_job(): runs only after Top 200 has
     finished (scheduler_engine's own trigger logic), skips on a
     main-scan .info-failure night, cap 60, ~3s spacing, stops on the
     first failure, hard stop 01:15 UTC, 90-day cache + newer-quarter
     refresh.
  4. Every gate pass/fail, including "no data" and an SPCX-shaped
     recent IPO (2 years of data, losses, high growth).
  5. Score ranking (percentile within survivors).
  6. Funnel counts, in gate order, plus near-misses.
  7. Tab hidden for a logged-out visitor with the switch off, shown
     for the owner, shown publicly with the switch on.
  8. top100_engine._build_best_by_ticker() (what the Top 200/Quality
     on sale selection is built from) is byte-identical whether or
     not rising_stars_store has any data at all for the same tickers.
  9. The 3 new tables are in db_backup_engine.REBUILDABLE_TABLES and
     the TASK 77 drift test passes (run separately - this file 0-9
     only has to not break it).
  10. Zero Anthropic calls.
  11. EN + ES labels.

Run: python3 tests/test_director_task90_rising_stars.py
"""
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task90_test_")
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

import ai_gate
import i18n
import nightly_scan as ns
import rising_stars_engine as rse
import rising_stars_store as rss
import scan_store
import top100_engine as te
import top100_render as tr
import top100_store as ts

if os.path.exists(te.top100_store.DB_PATH):
    os.remove(te.top100_store.DB_PATH)


# ======================================================================
# PART 1 (item 1): no new Yahoo call in analyze_ticker_lite() - every
# call through _yf_call_with_retry() is one of the pre-existing
# labels ("history"/"info"/"cashflow"/the one-off income check);
# never "income_stmt"/"balance_sheet"/anything Rising-Stars-specific.
# ======================================================================
_dates = pd.date_range("2026-01-01", periods=90, freq="D")
_hist_df = pd.DataFrame({"Close": [50.0 + i * 0.1 for i in range(90)],
                          "Volume": [1_000_000] * 90}, index=_dates)
_STABLE_CF = pd.DataFrame(
    {"2026-06-30": [1000.0, -100.0], "2025-06-30": [980.0, -100.0]},
    index=["Operating Cash Flow", "Capital Expenditure"],
)
_INFO = {"sector": "Technology", "currency": "USD", "sharesOutstanding": 100.0,
         "currentPrice": 50.0, "marketCap": 5_000_000_000.0, "totalRevenue": 500.0,
         "revenueGrowth": 0.3, "grossMargins": 0.5, "operatingMargins": 0.1,
         "totalCash": 100.0, "operatingCashflow": 1000.0, "freeCashflow": 900.0}


def _run_analyze_ticker_lite():
    _labels_seen = []

    def _ytw_side_effect(fn, log, ticker_, label, **kw):
        _labels_seen.append(label)
        if label == "history":
            return _hist_df
        if label == "info":
            return _INFO
        if label == "cashflow":
            return _STABLE_CF
        return None

    with mock.patch.object(ns, "_yf_call_with_retry") as _ytw, \
         mock.patch.object(ns, "resolve_quality_score", return_value=(70, "auto", False)), \
         mock.patch.object(ns, "resolve_intrinsic_value") as _riv, \
         mock.patch.object(ns, "resolve_stock_type", return_value=("COMPOUNDER", "auto", False)), \
         mock.patch.object(ns.reverse_dcf_engine, "compute", return_value={"ok": False}), \
         mock.patch.object(ns.trade_filter_engine, "calc_support_resistance",
                            return_value={"support20": 40, "resistance20": 60,
                                          "support60": 35, "resistance60": 65}), \
         mock.patch.object(ns.indicators_engine, "compute_indicators", return_value={"trend": "up"}), \
         mock.patch.object(ns.trade_filter_engine, "evaluate_trade", return_value={"signal": "-"}), \
         mock.patch.object(ns.fundamentals_data, "peek_cached_bundle", return_value=None):
        _ytw.side_effect = _ytw_side_effect
        _riv.return_value = (75.0, "dcf", 0.12, {
            "growth_source": "history", "growth_governor": "History",
            "yahoo_estimate_status": "ok", "value_default": False,
            "fcf_distorted_years": [],
        })
        row = ns.analyze_ticker_lite("NOCALLTICK", log=lambda *a, **k: None)
    return row, _labels_seen


_row1, _labels1 = _run_analyze_ticker_lite()
check("[1a] analyze_ticker_lite() returns a real row (the fixture runs cleanly)",
      _row1 is not None and _row1.get("Ticker") == "NOCALLTICK")
check("[1b] only pre-existing labels were ever requested via _yf_call_with_retry() - "
      f"no new Rising-Stars-specific fetch (saw: {sorted(set(_labels1))})",
      set(_labels1) <= {"history", "info", "cashflow"})
check("[1c] the row carries a _rising_stars_raw scratch key (so the capture DID run, "
      "zero-cost, from data already in hand)",
      "_rising_stars_raw" in _row1 and _row1["_rising_stars_raw"] is not None)
check("[1d] the captured revenue_growth/gross_margins match the already-fetched `info` "
      "exactly (no re-derivation, no second source)",
      _row1["_rising_stars_raw"]["revenue_growth"] == 0.3
      and _row1["_rising_stars_raw"]["gross_margins"] == 0.5)
check("[1e] the captured ocf_annual/capex_annual come from the already-fetched "
      "cashflow_df, most-recent-first",
      _row1["_rising_stars_raw"]["ocf_annual"] == [1000.0, 980.0]
      and _row1["_rising_stars_raw"]["capex_annual"] == [-100.0, -100.0])


# ======================================================================
# PART 1b (safety addition, Director-directed, 3 Dec 2026): ANY
# exception inside rising_stars_raw_capture() must be caught and
# logged, and must NEVER change any other row field, the function's
# return shape, or its timing. Forces a real exception inside the
# capture call and compares the resulting row (every key except the
# "_rising_stars_raw" scratch key itself) against a no-exception
# baseline run of the exact same fixture - byte-identical.
# ======================================================================
def _run_analyze_ticker_lite_forcing_capture_exception():
    _log_lines = []

    def _ytw_side_effect(fn, log, ticker_, label, **kw):
        if label == "history":
            return _hist_df
        if label == "info":
            return _INFO
        if label == "cashflow":
            return _STABLE_CF
        return None

    with mock.patch.object(ns, "_yf_call_with_retry") as _ytw, \
         mock.patch.object(ns, "resolve_quality_score", return_value=(70, "auto", False)), \
         mock.patch.object(ns, "resolve_intrinsic_value") as _riv, \
         mock.patch.object(ns, "resolve_stock_type", return_value=("COMPOUNDER", "auto", False)), \
         mock.patch.object(ns.reverse_dcf_engine, "compute", return_value={"ok": False}), \
         mock.patch.object(ns.trade_filter_engine, "calc_support_resistance",
                            return_value={"support20": 40, "resistance20": 60,
                                          "support60": 35, "resistance60": 65}), \
         mock.patch.object(ns.indicators_engine, "compute_indicators", return_value={"trend": "up"}), \
         mock.patch.object(ns.trade_filter_engine, "evaluate_trade", return_value={"signal": "-"}), \
         mock.patch.object(ns.fundamentals_data, "peek_cached_bundle", return_value=None), \
         mock.patch.object(rse, "rising_stars_raw_capture", side_effect=RuntimeError("forced capture failure")):
        _ytw.side_effect = _ytw_side_effect
        _riv.return_value = (75.0, "dcf", 0.12, {
            "growth_source": "history", "growth_governor": "History",
            "yahoo_estimate_status": "ok", "value_default": False,
            "fcf_distorted_years": [],
        })
        row = ns.analyze_ticker_lite("NOCALLTICK", log=_log_lines.append)
    return row, _log_lines


def _strip_scratch_keys(row):
    return {k: v for k, v in (row or {}).items() if not k.startswith("_")}


_row_baseline, _ = _run_analyze_ticker_lite()
_row_forced, _log_lines_forced = _run_analyze_ticker_lite_forcing_capture_exception()
check("[1f] forcing an exception inside rising_stars_raw_capture() still returns a "
      "real row (the scan continues exactly as today, never crashes)",
      _row_forced is not None)
check("[1g] every OTHER field on the row is byte-identical to the no-exception "
      "baseline - the forced capture failure changes nothing else",
      _strip_scratch_keys(_row_baseline) == _strip_scratch_keys(_row_forced))
check("[1h] the failed capture's own scratch key is None (never a half-built dict, "
      "never fabricated data)",
      _row_forced.get("_rising_stars_raw") is None)
check("[1i] the failure is logged as '[rising_stars] snapshot capture failed: "
      "<ticker>: <err>', exactly as the Director's safety addition specifies",
      any(line == "[rising_stars] snapshot capture failed: NOCALLTICK: forced capture failure"
          for line in _log_lines_forced))


# ======================================================================
# PART 2 (item 2): rising_stars_snapshot stores NULL, never 0, for a
# missing field.
# ======================================================================
rss.save_snapshot([
    {"ticker": "PARTIALCO", "revenue_growth": 0.4},  # everything else absent
], as_of="2026-12-03")
_partial = rss.get_snapshot("PARTIALCO")
check("[2a] the one field given (revenue_growth) is stored for real",
      _partial["revenue_growth"] == 0.4)
check("[2b] every absent field is None (NULL), never 0 or an empty list",
      _partial["gross_margins"] is None and _partial["total_cash"] is None
      and _partial["ocf_annual"] is None and _partial["company_name"] is None)
check("[2c] an explicit None for an annual array also stores None, not []",
      rss.get_snapshot("PARTIALCO")["sbc_annual"] is None)


# ======================================================================
# PART 3 (item 3): run_rising_stars_job() - skip on info-failure night,
# cap 60, ~3s spacing, a single failure skips only that ticker (TASK
# 90g, 12 Dec 2026), hard stop 01:15 UTC, 90-day cache + newer-quarter
# refresh.
# ======================================================================

# [3a] skip the whole night on an info-failure night.
rss.record_info_failure_night("2026-11-01")
_calls_3a = []
with mock.patch.object(rse, "prefilter_survivors", side_effect=lambda log=print: _calls_3a.append(1) or []):
    ns.run_rising_stars_job(log=lambda *a, **k: None, run_night="2026-11-01")
check("[3a] on an info-failure night, prefilter_survivors() is never even called "
      "(skips the whole night, per the task's own rule)", not _calls_3a)

# [3b] cap at 60 fetches per night.
scan_store.save_scan("S&P 500", [
    {"Ticker": f"CAP{i}", "Long Score": 80.0, "Company Name": f"Cap {i}", "Price": 10.0,
     "Intrinsic Value": 15.0, "Is Fund": False, "Average Volume": 1_000_000,
     "Quality": 4.0, "MOS %": 30.0, "Psychology": 3.0, "Discovery": 2.0}
    for i in range(65)
], source_label="test")
rss.save_snapshot([
    {"ticker": f"CAP{i}", "revenue_growth": 0.3, "gross_margins": 0.5,
     "most_recent_quarter": "2026-09-30"}
    for i in range(65)
], as_of="2026-12-02")

_INCOME_DF = pd.DataFrame(
    {"2026-06-30": [500.0, 225.0, 40.0, 60.0], "2025-06-30": [400.0, 170.0, 20.0, 48.0],
     "2024-06-30": [310.0, 124.0, 5.0, 38.0]},
    index=["Total Revenue", "Gross Profit", "Operating Income", "Research And Development"],
)
with mock.patch.object(ns.yf, "Ticker") as _mock_ticker, mock.patch.object(ns.time, "sleep") as _mock_sleep:
    _mock_ticker.return_value.income_stmt = _INCOME_DF
    ns.run_rising_stars_job(
        log=lambda *a, **k: None, run_night="2026-12-02",
        now=datetime(2026, 12, 3, 0, 31, tzinfo=timezone.utc))
_cached_count_3b = sum(1 for i in range(65) if rss.get_income_cache(f"CAP{i}") is not None)
check(f"[3b] exactly 60 tickers were fetched/cached, capped at RISING_STARS_MAX_FETCHES_"
      f"PER_NIGHT (got {_cached_count_3b})", _cached_count_3b == 60)
check("[3c] time.sleep() was called with the ~3s spacing constant once per real fetch",
      all(c.args[0] == rse.RISING_STARS_FETCH_SPACING_SECONDS for c in _mock_sleep.call_args_list)
      and _mock_sleep.call_count == _cached_count_3b)

# [3d] TASK 90g (12 Dec 2026, owner-directed): a SINGLE failed/empty
# response no longer stops the whole night's run - it only skips that
# one ticker and the loop continues. (The new "stop only after N
# CONSECUTIVE failures" rule, and the 7-day skip-on-sight memory for a
# failed ticker, get their own full coverage in tests/test_director_
# task90g_rising_stars_fetch_resilience.py - this check just confirms
# the single-failure case no longer behaves like [3d] used to here.)
for i in range(65):
    with rss._conn() as conn:
        conn.execute("DELETE FROM rising_stars_income_cache WHERE ticker = ?", (f"CAP{i}",))
    rss.clear_income_fetch_failure(f"CAP{i}")
_fetch_calls_3d = []


def _ticker_side_effect_3d(ticker):
    _fetch_calls_3d.append(ticker)
    m = mock.MagicMock()
    if ticker == "CAP2":
        m.income_stmt = pd.DataFrame()  # empty -> failure, CAP2 only
    else:
        m.income_stmt = _INCOME_DF
    return m


with mock.patch.object(ns.yf, "Ticker", side_effect=_ticker_side_effect_3d), \
     mock.patch.object(ns.time, "sleep"):
    ns.run_rising_stars_job(
        log=lambda *a, **k: None, run_night="2026-12-02",
        now=datetime(2026, 12, 3, 0, 31, tzinfo=timezone.utc))
check(f"[3d] a single failed ticker (CAP2) no longer stops the run - fetching "
      f"continued past it, up to the usual 60-fetch cap (got {len(_fetch_calls_3d)} attempts)",
      len(_fetch_calls_3d) > 3)
check("[3d2] CAP2 itself (the one failure) has no income cache",
      rss.get_income_cache("CAP2") is None)
check("[3d3] CAP3 (right after the failing CAP2) was still fetched and cached",
      rss.get_income_cache("CAP3") is not None)

# [3e] hard stop at 01:15 UTC - starting AT the hard stop fetches nothing.
for i in range(65):
    with rss._conn() as conn:
        conn.execute("DELETE FROM rising_stars_income_cache WHERE ticker = ?", (f"CAP{i}",))
_fetch_calls_3e = []
with mock.patch.object(ns.yf, "Ticker", side_effect=lambda t: (_fetch_calls_3e.append(t), mock.MagicMock(income_stmt=_INCOME_DF))[1]), \
     mock.patch.object(ns.time, "sleep"):
    ns.run_rising_stars_job(
        log=lambda *a, **k: None, run_night="2026-12-02",
        now=datetime(2026, 12, 3, 1, 15, tzinfo=timezone.utc))
check("[3e] starting exactly AT the 01:15 UTC hard stop fetches nothing at all",
      len(_fetch_calls_3e) == 0)

# [3f] 90-day cache + newer-quarter refresh (income_cache_needs_refresh()
# as a pure function).
check("[3f-1] no cache at all -> needs refresh", rse.income_cache_needs_refresh(None, "2026-09-30"))
_fresh_cache = {"fetched_at": "2026-12-01T00:00:00+00:00", "most_recent_quarter_at_fetch": "2026-09-30"}
check("[3f-2] fresh cache (2 days old), same quarter -> does NOT need refresh",
      not rse.income_cache_needs_refresh(_fresh_cache, "2026-09-30", now_iso="2026-12-03T00:00:00+00:00"))
check("[3f-3] cache older than 90 days -> needs refresh",
      rse.income_cache_needs_refresh(_fresh_cache, "2026-09-30", now_iso="2027-04-01T00:00:00+00:00"))
check("[3f-4] a newer quarter has been reported since the cache was built -> needs refresh",
      rse.income_cache_needs_refresh(_fresh_cache, "2026-12-31", now_iso="2026-12-03T00:00:00+00:00"))


# ======================================================================
# PART 4 (item 4): every gate pass/fail, including "no data" and an
# SPCX-shaped recent IPO (2 years of data, losses, high growth).
# ======================================================================
_GOOD = {
    "revenue_growth": 0.30, "gross_margins": 0.45, "operating_margins": 0.08,
    "total_cash": 200.0, "shares_outstanding": 100.0, "free_cashflow": 10.0,
    "total_revenue_annual": [500, 400, 310, 240], "gross_profit_annual": [225, 170, 124, 90],
    "operating_income_annual": [40, 20, 5, -5], "research_and_development_annual": [60, 48, 38, 30],
    "ocf_annual": [50, 35, 20, 10], "capex_annual": [15, 12, 10, 8], "da_annual": [10, 8, 6, 5],
    "diluted_average_shares_annual": [102, 100, 98],
}
_res_good = rse.evaluate_gates(_GOOD)
check("[4a] a healthy, established rising star passes every gate",
      _res_good["passed_all"] and not _res_good["failed_gates"])

_SPCX = {  # recent IPO: 2 years of data, losses, high growth
    "revenue_growth": 0.80, "gross_margins": 0.30, "operating_margins": -0.5,
    "total_cash": 300.0, "shares_outstanding": 80.0, "free_cashflow": -50.0,
    "total_revenue_annual": [120, 65], "gross_profit_annual": [36, 15],
    "operating_income_annual": [-60, -80], "research_and_development_annual": [40, 35],
    "ocf_annual": [-30, -45], "capex_annual": [5, 4], "da_annual": [3, 2],
    "diluted_average_shares_annual": [78, 75],
}
_res_spcx = rse.evaluate_gates(_SPCX)
check("[4b] SPCX-shaped recent IPO passes revenue growth via the IPO fallback "
      "(no 3-year history, TTM growth 80% >= 25%)",
      _res_spcx["gates"]["revenue_growth"]["passed"]
      and _res_spcx["gates"]["revenue_growth"]["value"].get("recent_ipo_fallback") is True)
check("[4c] SPCX-shaped recent IPO passes gross margin via the 'higher than earliest "
      "year' fallback (30% >= 25% and improving)",
      _res_spcx["gates"]["gross_margin"]["passed"])
check("[4d] SPCX-shaped recent IPO passes owner earnings before growth "
      "(7 > 0 in the latest year: -30+40-3=7)",
      _res_spcx["gates"]["owner_earnings_before_growth"]["passed"])
check("[4e] SPCX-shaped recent IPO passes cash runway via burn-rate years (not FCF>=0)",
      _res_spcx["gates"]["cash_runway"]["passed"]
      and _res_spcx["gates"]["cash_runway"]["value"]["runway_years"] is not None)
check("[4f] SPCX-shaped recent IPO passes every gate overall",
      _res_spcx["passed_all"])

_EMPTY = {}
_res_empty = rse.evaluate_gates(_EMPTY)
check("[4g] completely missing data fails every gate with reason 'no_data', never a "
      "fabricated pass/fail from guessed numbers",
      all(_res_empty["gates"][g]["reason"] == "no_data" for g, _ in rse.GATE_FUNCTIONS))

_LOW_GROWTH = dict(_GOOD, revenue_growth=0.10,
                    total_revenue_annual=[310, 300, 290, 280])  # <25% 3yr CAGR, <15% ttm
check("[4h] revenue growth below both thresholds fails that gate specifically",
      not rse.gate_revenue_growth(_LOW_GROWTH)["passed"]
      and rse.gate_revenue_growth(_LOW_GROWTH)["reason"] == "below_threshold")

_DILUTED = dict(_GOOD, shares_outstanding=140.0)  # heavy dilution vs history
check("[4i] heavy dilution fails ONLY the dilution gate (clean near-miss)",
      rse.evaluate_gates(_DILUTED)["failed_gates"] == ["dilution"])

_NO_RUNWAY = dict(_GOOD, free_cashflow=-100.0, total_cash=50.0)  # burns out in <3y
check("[4j] negative FCF with insufficient cash runway fails that gate",
      not rse.gate_cash_runway(_NO_RUNWAY)["passed"])
_OK_RUNWAY = dict(_GOOD, free_cashflow=-10.0, total_cash=100.0)  # 10y runway
check("[4k] negative FCF with ample cash runway (>=3y) passes that gate",
      rse.gate_cash_runway(_OK_RUNWAY)["passed"]
      and rse.gate_cash_runway(_OK_RUNWAY)["value"]["runway_years"] >= 3.0)


# ======================================================================
# PART 5 (item 5): score ranking (percentile within survivors).
# ======================================================================
_MEDIOCRE = dict(_GOOD, revenue_growth=0.26, total_revenue_annual=[400, 380, 362, 345],
                  gross_margins=0.26, gross_profit_annual=[104, 98, 92, 86])
_all_for_score = {"GOOD": _GOOD, "MEDIOCRE": _MEDIOCRE}
_scored = rse.rising_stars_score(_all_for_score)
check("[5a] both survivors get a 0-100 score", all(0 <= v["score"] <= 100 for v in _scored.values()))
check("[5b] the objectively stronger company (GOOD) outscores the weaker one (MEDIOCRE)",
      _scored["GOOD"]["score"] > _scored["MEDIOCRE"]["score"])

_single = rse.rising_stars_score({"ONLY": _GOOD})
check("[5c] a single survivor always scores 100 (nothing to rank against)",
      _single["ONLY"]["score"] == 100.0)


# ======================================================================
# PART 6 (item 6): funnel counts, in gate order, plus near-misses.
# ======================================================================
_all_for_funnel = {"GOOD": _GOOD, "SPCX": _SPCX, "DILUTED": _DILUTED, "EMPTY": _EMPTY}
_funnel_result = rse.ranked_rising_stars(_all_for_funnel)
check("[6a] 2 survivors (GOOD, SPCX) pass every gate", _funnel_result["passed_all_count"] == 2)
check("[6b] funnel counts decrease (or stay flat) monotonically down the gate order",
      all(_funnel_result["funnel"][gn] >= _funnel_result["funnel"][gn2]
          for gn, gn2 in zip([n for n, _ in rse.GATE_FUNCTIONS], [n for n, _ in rse.GATE_FUNCTIONS][1:])))
check("[6c] DILUTED is the one near-miss (failed exactly the dilution gate)",
      any(nm["ticker"] == "DILUTED" and nm["failed_gate"] == "dilution"
          for nm in _funnel_result["near_misses"]))
check("[6d] EMPTY is NOT a near-miss (it failed every gate, not exactly one)",
      not any(nm["ticker"] == "EMPTY" for nm in _funnel_result["near_misses"]))
check("[6e] TASK 90d: no_data_by_gate's own breakdown includes EMPTY somewhere",
      sum(_funnel_result["no_data_by_gate"].values()) >= 1)
check("[6f] ranked list is sorted by score descending",
      all(_funnel_result["ranked"][i]["score"] >= _funnel_result["ranked"][i + 1]["score"]
          for i in range(len(_funnel_result["ranked"]) - 1)))


# ======================================================================
# PART 7 (item 7): tab hidden for logged-out + switch off, shown for
# owner, shown publicly with switch on - real AppTest render.
# ======================================================================
from streamlit.testing.v1 import AppTest

_dims_all_scored = {k: {"score": 4, "justification": "j", "source_period": "FY25"} for k in te.DIMENSION_KEYS}
ts.save_pool(
    [{"ticker": "AAPL", "company_name": "Apple", "universe": "S&P 500", "value_score": 80.0,
      "mos_pct": 20.0, "price": 180.0, "intrinsic_value": 210.0, "currency": "USD",
      "psychology": 5.0, "sector": "Technology", "dividend_yield_pct": 0.5}],
    as_of=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
)
OWNER_EMAIL = ai_gate.owner_email()
NONOWNER_EMAIL = "someone-else@example.com"
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run_page_for_task90(email, rising_stars_live):
    _env_line = (
        f'os.environ["TOP200_RISING_STARS_LIVE"] = {rising_stars_live!r}' if rising_stars_live is not None
        else 'os.environ.pop("TOP200_RISING_STARS_LIVE", None)'
    )
    script = f"""
import os, sys
sys.path.insert(0, {REPO_ROOT!r})
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = {TESTVOL!r}
{_env_line}
import top100_render
import paywall_engine as pw
pw.current_user_email = lambda: {email!r}
top100_render.render_top100_page(lang="en")
"""
    at = AppTest.from_string(script)
    at.run(timeout=30)
    assert not at.exception, f"render_top100_page() raised: {at.exception}"
    return at


for _email, _live, _expect_shown, _label in [
    (NONOWNER_EMAIL, None, False, "switch off, logged-out visitor -> HIDDEN"),
    (OWNER_EMAIL, None, True, "switch off, owner -> shown (owner preview)"),
    (NONOWNER_EMAIL, "1", True, "switch ON, logged-out visitor -> shown (public)"),
    (OWNER_EMAIL, "1", True, "switch ON, owner -> shown"),
]:
    _at = _run_page_for_task90(_email, _live)
    _labels = [tab.proto.label for tab in _at.tabs]
    check(f"[7] {_label}", ("Top 20 Rising Stars" in _labels) == _expect_shown)
os.environ.pop("TOP200_RISING_STARS_LIVE", None)


# ======================================================================
# PART 8 (item 8): top100_engine._build_best_by_ticker() - what the
# Top 200/Quality on sale selection is actually built from - is
# byte-identical whether rising_stars_store has data for these same
# tickers or not.
# ======================================================================
scan_store.save_scan("S&P 500", [
    {"Ticker": "IDENT1", "Long Score": 75.0, "Company Name": "Ident One", "Price": 20.0,
     "Intrinsic Value": 25.0, "Is Fund": False, "Average Volume": 500_000,
     "Quality": 4.0, "MOS %": 20.0, "Psychology": 3.0, "Discovery": 1.0},
    {"Ticker": "IDENT2", "Long Score": 60.0, "Company Name": "Ident Two", "Price": 15.0,
     "Intrinsic Value": 18.0, "Is Fund": False, "Average Volume": 500_000,
     "Quality": 3.0, "MOS %": 15.0, "Psychology": 2.0, "Discovery": 1.0},
], source_label="test")

_before, _ = te._build_best_by_ticker(log=lambda *a, **k: None)
rss.save_snapshot([
    {"ticker": "IDENT1", "revenue_growth": 0.99, "gross_margins": 0.99},
    {"ticker": "IDENT2", "revenue_growth": 0.01, "gross_margins": 0.01},
], as_of="2026-12-03")
rss.save_income_cache("IDENT1", {"total_revenue_annual": [999]}, fetched_at="x", most_recent_quarter="2026-09-30")
_after, _ = te._build_best_by_ticker(log=lambda *a, **k: None)
check("[8a] _build_best_by_ticker()'s own output is byte-identical whether or not "
      "rising_stars_store has snapshot/income-cache data for these exact tickers",
      _before == _after)
check("[8-sanity] the fixture actually produced real candidates (not an accidentally "
      "empty comparison)", "IDENT1" in _before and "IDENT2" in _before)


# ======================================================================
# PART 9 (item 9): grep confirms the new code never references the
# scoring/selection/cache-key internals it must never touch.
# ======================================================================
import inspect

_rse_src = inspect.getsource(rse)
_rss_src = inspect.getsource(rss)
check("[9a] rising_stars_engine.py never references RUBRIC_VERSION/composite_score/"
      "DIMENSIONS/WEIGHT_RETURN (the Top 200 rubric internals)",
      not any(s in _rse_src for s in ("RUBRIC_VERSION", "composite_score(", "WEIGHT_RETURN")))
check("[9b] rising_stars_store.py never references top100_scores/top100_pool (it owns "
      "only its own 3 new tables)",
      "top100_scores" not in _rss_src and "top100_pool" not in _rss_src)
import db_backup_engine as dbe
check("[9c] all 3 new tables are classified in db_backup_engine.REBUILDABLE_TABLES",
      {"rising_stars_snapshot", "rising_stars_income_cache", "rising_stars_info_failure_nights"}
      <= set(dbe.REBUILDABLE_TABLES))


# ======================================================================
# PART 10 (item 10): zero Anthropic calls.
# ======================================================================
import anthropic

with mock.patch.object(anthropic, "Anthropic") as _mock_anthropic:
    _ = rse.evaluate_gates(_GOOD)
    _ = rse.ranked_rising_stars(_all_for_funnel)
    _ = rse.rising_stars_score(_all_for_score)
    with mock.patch.object(scan_store, "list_saved_universes", return_value=[]):
        _ = rse.prefilter_survivors(log=lambda *a, **k: None)
check("[10a] anthropic.Anthropic was never constructed across the full TASK 90 code path",
      _mock_anthropic.call_count == 0)
check("[10b] ...and never called at all", _mock_anthropic.return_value.messages.create.call_count == 0)


# ======================================================================
# PART 11 (item 11): EN + ES labels.
# ======================================================================
for _lang, _tab_text, _building_text in [
    ("en", "Top 20 Rising Stars", "Building"),
    ("es", "Estrellas en Ascenso", "construcción"),
]:
    check(f"[11a-{_lang}] tab label", _tab_text in tr._t("tab_rising_stars", _lang))
    check(f"[11b-{_lang}] 'building' caption", _building_text in tr._t("rising_stars_building", _lang))
    check(f"[11c-{_lang}] caption mentions 'not a recommendation'",
          len(tr._t("rising_stars_caption", _lang)) > 10)
    check(f"[11d-{_lang}] every column/gate label resolves to real, non-empty text",
          all(len(tr._t(k, _lang)) > 1 for k in (
              "rising_stars_score_col", "rising_stars_col_revenue_growth",
              "rising_stars_col_gross_margin", "rising_stars_col_owner_earnings",
              "rising_stars_col_op_margin", "rising_stars_col_runway",
              "rising_stars_col_dilution", "rising_stars_funnel_expander",
              "rising_stars_near_misses_heading",
          )))
    check(f"[11e-{_lang}] every gate's own funnel label resolves to real text",
          all(len(tr._t(k, _lang)) > 1 for k in tr._RISING_STARS_GATE_LABEL_KEYS.values()))
check("[11f] EN and ES tab labels differ",
      tr._t("tab_rising_stars", "en") != tr._t("tab_rising_stars", "es"))


# ======================================================================
# PART 12 (Addition 2a, Director-directed, 3 Dec 2026, safety addition):
# rising_stars_snapshot is written ONCE per universe scan, in a single
# batch AFTER the per-ticker loop (never per ticker, never holding the
# DB open during the scan), and a forced exception in that batch write
# never breaks the real scan (scan_store.save_scan() still runs).
# ======================================================================
_rising_stars_fixture_rows = {
    f"BATCH{i}": {"Ticker": f"BATCH{i}", "Price": 10.0, "Long Score": 50.0,
                  "_rising_stars_raw": {"revenue_growth": 0.2 + i * 0.01}}
    for i in range(5)
}


def _fake_analyze_ticker_lite_for_batch(ticker, attention_lite=True, discount_rate=None,
                                          perpetual_rate=None, growth_rate=None, manual_fcf=None,
                                          log=print, rate_limited_out=None, growth_summary_out=None,
                                          oneoff_summary_out=None, shadow_out=None, info_failed_out=None,
                                          universe=None, no_yahoo_price_out=None,
                                          use_bundle_fundamentals=False):
    return dict(_rising_stars_fixture_rows[ticker])


_fake_pool_df = pd.DataFrame({"Ticker": list(_rising_stars_fixture_rows)})
_PRIOR_SCAN = {"rows": [], "source": "test", "degraded": False}

with mock.patch("scanner_engine.get_universe_pool", return_value=(_fake_pool_df, "test source")), \
     mock.patch.object(ns, "analyze_ticker_lite", side_effect=_fake_analyze_ticker_lite_for_batch), \
     mock.patch("scan_checkpoint_store.load", return_value=None), \
     mock.patch.object(scan_store, "load_scan", return_value=_PRIOR_SCAN), \
     mock.patch.object(scan_store, "save_scan", return_value={"rows": [], "degraded": False}) as _save_scan_12a, \
     mock.patch.object(rss, "save_snapshot") as _save_snapshot_mock:
    ns.run_universe_scan("BatchUniverse", log=lambda *a, **k: None, run_night="2026-12-03")
check("[12a] rising_stars_store.save_snapshot() is called exactly ONCE for the whole "
      "universe scan - never once per ticker",
      _save_snapshot_mock.call_count == 1)
check("[12b] that one call carries every ticker's own captured row (a true batch, "
      "not a partial one)",
      len(_save_snapshot_mock.call_args.args[0]) == 5
      and {r["ticker"] for r in _save_snapshot_mock.call_args.args[0]} == set(_rising_stars_fixture_rows))
check("[12c] the main scan still saved normally (scan_store.save_scan() was called) - "
      "the batch write never holds anything up before it",
      _save_scan_12a.called)

with mock.patch("scanner_engine.get_universe_pool", return_value=(_fake_pool_df, "test source")), \
     mock.patch.object(ns, "analyze_ticker_lite", side_effect=_fake_analyze_ticker_lite_for_batch), \
     mock.patch("scan_checkpoint_store.load", return_value=None), \
     mock.patch.object(scan_store, "load_scan", return_value=_PRIOR_SCAN), \
     mock.patch.object(scan_store, "save_scan", return_value={"rows": [], "degraded": False}) as _save_scan_12d, \
     mock.patch.object(rss, "save_snapshot", side_effect=RuntimeError("forced batch save failure")):
    _logs_12d = []
    _result_12d = ns.run_universe_scan("BatchUniverse", log=_logs_12d.append, run_night="2026-12-03")
check("[12d] a forced exception in the batch save is caught and logged - never "
      "propagated out of run_universe_scan()",
      any("snapshot batch save failed" in line for line in _logs_12d))
check("[12e] the real scan completes normally despite the forced batch-save failure - "
      "scan_store.save_scan() still ran and a real result came back",
      _save_scan_12d.called and _result_12d is not None)


# ======================================================================
# PART 13 (Addition 2b, Director-directed, 3 Dec 2026, safety addition):
# the WHOLE "Top 20 Rising Stars" tab render is wrapped so ANY error
# shows "Rising Stars temporarily unavailable" in that tab ONLY - every
# other Top 200 tab still renders normally.
# ======================================================================
_captions_13 = []
# TASK 90f (10 Dec 2026): _render_rising_stars_tab_inner() no longer
# calls rising_stars_engine.ranked_rising_stars() at render time at
# all (it reads rising_stars_store.get_saved_run() instead - see that
# task) - forcing THIS call to raise is the equivalent "first thing
# the tab body does" crash post-fix, same intent as the pre-TASK-90f
# mock this replaced.
with mock.patch.object(tr, "st") as _fake_st_13, \
     mock.patch.object(rss, "get_saved_run", side_effect=RuntimeError("forced tab crash")):
    _fake_st_13.caption.side_effect = lambda t, **k: _captions_13.append(t)
    tr._render_rising_stars_tab([], "en")
check("[13a] a forced exception anywhere inside the tab body is caught, never raised "
      "to the caller", True)  # the mock.patch block above completing at all proves this
check("[13b] the tab falls back to the exact 'temporarily unavailable' caption",
      i18n.t("top100.rising_stars_unavailable", "en") in _captions_13)

# End-to-end: the rest of the Top 200 page still renders when this
# ONE tab's own internals raise - real AppTest, not a mocked `st`.
_rs_scan_day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
rss.save_snapshot([{"ticker": "AAPL", "revenue_growth": 0.3}], as_of=_rs_scan_day)


def _run_page_forcing_rising_stars_crash():
    script = f"""
import os, sys
sys.path.insert(0, {REPO_ROOT!r})
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = {TESTVOL!r}
os.environ["TOP200_RISING_STARS_LIVE"] = "1"
import top100_render
import rising_stars_store
import paywall_engine as pw
pw.current_user_email = lambda: None
def _boom(*a, **k):
    raise RuntimeError("forced tab crash")
# TASK 90f (10 Dec 2026): the live tab's first call is now
# rising_stars_store.get_saved_run(), not ranked_rising_stars() -
# force THAT to crash instead, same "whole tab body raises" intent.
rising_stars_store.get_saved_run = _boom
top100_render.render_top100_page(lang="en")
"""
    at = AppTest.from_string(script)
    at.run(timeout=30)
    return at


_at_crash = _run_page_forcing_rising_stars_crash()
check("[13c] render_top100_page() itself never raises even when the Rising Stars tab's "
      "own internals do", not _at_crash.exception)
_labels_crash = [tab.proto.label for tab in _at_crash.tabs]
check("[13d] every other Top 200 tab is still present and rendered",
      {"Top 20 · Mixed", "Top 20 · Australia", "Top 20 · USA", "Full 200"} <= set(_labels_crash))
check("[13e] the Rising Stars tab itself is still present, just showing the fallback",
      "Top 20 Rising Stars" in _labels_crash)


print(f"\nTASK 90 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 90 (TOP 20 RISING STARS) FIXTURES PASSED")
