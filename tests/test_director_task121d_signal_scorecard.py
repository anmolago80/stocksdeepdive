"""
TASK 121D (Director-directed, owner-approved spec, 30 Dec 2026) - the
Signal scorecard: an independent, buy-and-hold track record of how
well Top 200 shortlisting performs. Each company is bought ONCE, on
the first night it ever appears in the Top 200 (any tab, incl. ASX
additions), held forever (even after it drops out), with a re-entry
keeping the ORIGINAL entry. Scored by its own "X of 6" rubric
(different from signal_record_engine.signals_for_row()).

All fixtures are synthetic. No outbound network - every yfinance/
fundamentals_data call this file could reach is either never invoked
(the store/engine functions under test never call them) or mocked
where the job module's own fallback path is exercised.

Run: python3 tests/test_director_task121d_signal_scorecard.py
"""
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task121d_test_")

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
# PART 1: compute_entry_signals() - the "X of 6" rubric
# ======================================================================
print("PART 1: compute_entry_signals() rubric")

_bare = _signal_row()
_sigs = sse.compute_entry_signals(_bare)
check("[1a] a bare Top 200 row (no tabs/quality/stars/setback/gems/estimates) scores "
      "exactly 1 of 6 (top200_member only)",
      sum(_sigs.values()) == 1 and _sigs["sig_top200_member"])

_multi_tab = _signal_row(top20_tabs=["USA", "Mixed"])
check("[1b] being in MULTIPLE Top 20 tabs still counts the 'any_top20_tab' signal ONCE",
      sse.compute_entry_signals(_multi_tab)["sig_any_top20_tab"] is True)

_both_setback_gems = _signal_row(temp_setback_colour="green", cyclical_gems_pass=True)
check("[1c] Temporary setback green AND Cyclical gems pass BOTH true still counts "
      "'setback_or_gems' ONCE (not double-counted into a separate field)",
      sse.compute_entry_signals(_both_setback_gems)["sig_setback_or_gems"] is True)

_red_setback = _signal_row(temp_setback_colour="red")
check("[1d] Temporary setback RED does NOT count as a signal (only green/amber do)",
      sse.compute_entry_signals(_red_setback)["sig_setback_or_gems"] is False)

_amber_setback = _signal_row(temp_setback_colour="amber")
check("[1e] Temporary setback AMBER DOES count as a signal",
      sse.compute_entry_signals(_amber_setback)["sig_setback_or_gems"] is True)

_rising = _signal_row(estimate_revision_direction="up")
check("[1f] estimates rising ('up') counts the signal",
      sse.compute_entry_signals(_rising)["sig_estimates_rising"] is True)
_flat = _signal_row(estimate_revision_direction="flat")
check("[1g] estimates FLAT does NOT count the signal",
      sse.compute_entry_signals(_flat)["sig_estimates_rising"] is False)

_all_six = _signal_row(top20_tabs=["USA"], quality_on_sale=True, rising_stars=True,
                        temp_setback_colour="green", estimate_revision_direction="up")
check("[1h] a row with every signal true scores exactly 6 of 6",
      sum(sse.compute_entry_signals(_all_six).values()) == 6)

_near_cutoff_only = dict(_bare)
_near_cutoff_only["near_cutoff"] = True
check("[1i] near_cutoff is NEVER one of the 6 signals (Director's explicit exclusion) - "
      "compute_entry_signals() has no sig_near_cutoff key at all",
      "sig_near_cutoff" not in sse.compute_entry_signals(_near_cutoff_only))

check("[1j] rising_stars is weighted EXACTLY the same as every other signal (adds exactly "
      "1, same as quality_on_sale alone)",
      sum(sse.compute_entry_signals(_signal_row(rising_stars=True)).values())
      == sum(sse.compute_entry_signals(_signal_row(quality_on_sale=True)).values()))


# ======================================================================
# PART 2: signal_scorecard_store - position lifecycle
# ======================================================================
print()
print("PART 2: position store - entry-once, re-entry keeps original")

_sigs_a = sse.compute_entry_signals(_signal_row(quality_on_sale=True))
created_1 = sss.create_position_if_new(
    ticker="AAPL", entry_date="2026-01-05", entry_price=150.0, entry_currency="USD",
    entry_market="USA", entry_top20_tabs=["USA"], entry_estimate_revision_direction="up",
    signals=_sigs_a,
)
check("[2a] create_position_if_new() returns True on first creation", created_1 is True)

pos = sss.get_position("AAPL")
check("[2b] get_position() returns the stored entry price/date/currency/market",
      pos["entry_price"] == 150.0 and pos["entry_date"] == "2026-01-05"
      and pos["entry_currency"] == "USD" and pos["entry_market"] == "USA")
check("[2c] signal_count is derived from the signals dict (2 of 6: top200_member + "
      "quality_on_sale)", pos["signal_count"] == 2)
check("[2d] still_in_top200 defaults to True on creation", pos["still_in_top200"] is True)

# Re-entry attempt: same ticker, a LATER date, DIFFERENT price/signals.
created_2 = sss.create_position_if_new(
    ticker="AAPL", entry_date="2026-06-01", entry_price=999.0, entry_currency="USD",
    entry_market="USA", entry_top20_tabs=[], entry_estimate_revision_direction="down",
    signals=sse.compute_entry_signals(_signal_row()),
)
check("[2e] a SECOND create_position_if_new() call for the SAME ticker returns False "
      "(no new position created)", created_2 is False)
pos_after = sss.get_position("AAPL")
check("[2f] the ORIGINAL entry price/date/signals are untouched after the re-entry attempt "
      "(150.0 / 2026-01-05 / signal_count 2, never overwritten by the 999.0/2026-06-01 "
      "re-entry attempt)",
      pos_after["entry_price"] == 150.0 and pos_after["entry_date"] == "2026-01-05"
      and pos_after["signal_count"] == 2)

check("[2g] all_position_tickers() includes AAPL exactly once",
      sss.all_position_tickers().count("AAPL") == 1)

sss.update_still_in_top200("AAPL", False, "2026-07-01")
check("[2h] update_still_in_top200() flips the flag",
      sss.get_position("AAPL")["still_in_top200"] is False)


# ======================================================================
# PART 3: signal_scorecard_store - price history, held after exit
# ======================================================================
print()
print("PART 3: price history - held after exit, 10y retention")

for d, p in [("2026-01-05", 150.0), ("2026-02-05", 160.0), ("2026-03-05", 140.0),
             ("2026-07-01", 120.0), ("2026-07-02", 118.0)]:
    sss.append_price("AAPL", d, p)
series = sss.price_series("AAPL")
check("[3a] price_series() returns every appended price, ascending by date",
      [d for d, p in series] == ["2026-01-05", "2026-02-05", "2026-03-05",
                                  "2026-07-01", "2026-07-02"])
check("[3b] prices AFTER the position's own still_in_top200=False flip (2026-07-01, "
      "2026-07-02) are STILL present - price tracking continues after dropping out",
      any(d == "2026-07-02" for d, p in series))

sss.append_price("AAPL", "2026-01-05", 151.0)  # idempotent re-run for the same date
check("[3c] re-appending the SAME (ticker, date) overwrites rather than duplicating",
      len(sss.price_series("AAPL")) == 5 and
      [p for d, p in sss.price_series("AAPL") if d == "2026-01-05"][0] == 151.0)

check("[3d] latest_price_date() returns the most recent date",
      sss.latest_price_date("AAPL") == "2026-07-02")
check("[3e] latest_price_date() for an unknown ticker is None",
      sss.latest_price_date("NOPE") is None)

n_pruned = sss.prune_old_prices(log=lambda *a: None, retention_days=3650)
check("[3f] prune_old_prices() with the real 10-year retention prunes NOTHING for fixture "
      "dates this recent", n_pruned == 0 and len(sss.price_series("AAPL")) == 5)
n_pruned_tight = sss.prune_old_prices(log=lambda *a: None, retention_days=100)
check("[3g] a tight retention window DOES prune the oldest fixture rows",
      n_pruned_tight > 0)


# ======================================================================
# PART 4: index price store
# ======================================================================
print()
print("PART 4: index price store")

sss.append_index_price("USA", "2026-01-05", 4500.0)
sss.append_index_price("USA", "2026-07-02", 4800.0)
idx_series = sss.index_price_series("USA")
check("[4a] index_price_series() returns ascending (date, close) pairs",
      [d for d, c in idx_series] == ["2026-01-05", "2026-07-02"])


# ======================================================================
# PART 5: period math - compute_position_period_return()
# ======================================================================
print()
print("PART 5: period return/worst-drawdown math")

# A fresh ticker with a clean, fully-controlled price series.
_prices = [
    ("2025-01-01", 100.0), ("2025-01-15", 80.0), ("2025-01-31", 90.0),
    ("2025-02-15", 70.0), ("2025-02-28", 110.0),
]
result_1m = sse.compute_position_period_return(100.0, _prices, "2025-01-01", "1m")
check("[5a] 1m return from 100 -> ~90 (end-of-Jan price) is about -10%",
      result_1m is not None and abs(result_1m["return_pct"] - (-10.0)) < 1.0)
check("[5b] worst drawdown over the 1m window captures the mid-period low (100->80, -20%), "
      "not just the start/end prices (100->90, -10%)",
      result_1m["worst_drawdown_pct"] <= -19.0)

result_no_data = sse.compute_position_period_return(100.0, _prices, "2025-01-01", "10y")
check("[5c] a period FAR beyond the available price history returns None (fails open, "
      "never a guessed return)", result_no_data is None)

_recovery_prices = [
    ("2025-01-01", 100.0), ("2025-01-10", 80.0), ("2025-01-20", 90.0), ("2025-01-31", 110.0),
]
result_recovery = sse.compute_position_period_return(100.0, _recovery_prices, "2025-01-01", "1m")
check("[5d] a 1-month return that recovers (100 -> 110 by period end) still reports the "
      "worst INTRA-period drawdown, not 0% just because it ended up higher",
      result_recovery is not None and result_recovery["worst_drawdown_pct"] <= -19.0
      and result_recovery["return_pct"] > 0)

# compute_index_period_return
_index_prices = [("2025-01-01", 1000.0), ("2025-01-31", 1050.0)]
idx_ret = sse.compute_index_period_return(_index_prices, "2025-01-01", "1m")
check("[5e] compute_index_period_return() computes the same style of % return for the index",
      idx_ret is not None and abs(idx_ret - 5.0) < 0.5)
idx_ret_missing = sse.compute_index_period_return([], "2025-01-01", "1m")
check("[5f] a missing index series returns None, not a crash", idx_ret_missing is None)


# ======================================================================
# PART 6: period eligibility
# ======================================================================
print()
print("PART 6: period_eligible()")

check("[6a] a position entered 2025-01-01, as of 2025-01-20, is NOT yet 1m-eligible",
      sse.period_eligible("2025-01-01", "2025-01-20", "1m") is False)
check("[6b] the SAME position, as of 2025-02-01, IS 1m-eligible (the month has elapsed)",
      sse.period_eligible("2025-01-01", "2025-02-01", "1m") is True)
check("[6c] a position entered 2020-01-01, as of 2025-06-01, is NOT yet 10y-eligible",
      sse.period_eligible("2020-01-01", "2025-06-01", "10y") is False)


# ======================================================================
# PART 7: aggregate_table() - the group-level math
# ======================================================================
print()
print("PART 7: aggregate_table()")

empty_agg = sse.aggregate_table([])
check("[7a] an EMPTY period/group shows the 'too few to judge' message, never a fabricated "
      "0% average", empty_agg["companies"] == 0 and empty_agg["too_few"] is True
      and empty_agg["avg_return_pct"] is None)

_enriched_small = [{"return_pct": 10.0, "index_return_pct": 5.0, "worst_drawdown_pct": -5.0}
                   for _ in range(5)]
small_agg = sse.aggregate_table(_enriched_small)
check("[7b] fewer than MIN_POSITIONS_FOR_TABLE (10) positions is flagged too_few=True, "
      "but the math is STILL computed (greyed, not hidden)",
      small_agg["too_few"] is True and small_agg["avg_return_pct"] == 10.0)

_enriched_big = (
    [{"return_pct": 10.0, "index_return_pct": 5.0, "worst_drawdown_pct": -5.0} for _ in range(8)]
    + [{"return_pct": -30.0, "index_return_pct": 0.0, "worst_drawdown_pct": -40.0} for _ in range(4)]
)
big_agg = sse.aggregate_table(_enriched_big)
check("[7c] 12 positions clears the too-few threshold", big_agg["too_few"] is False)
check("[7d] avg_return_pct is the simple average of every position's own return "
      "((10*8 + -30*4)/12 = 3.33...)",
      abs(big_agg["avg_return_pct"] - (10.0 * 8 - 30.0 * 4) / 12) < 0.01)
check("[7e] vs_index_pct is the AVERAGE of (company return - its own index return), not "
      "avg(company) - avg(index) ((5*8 + -30*4)/12 = 23.33...)",
      abs(big_agg["vs_index_pct"] - (5.0 * 8 - 30.0 * 4) / 12) < 0.01)
check("[7f] pct_beat_index counts positions whose OWN return beat their OWN index (8 of 12)",
      abs(big_agg["pct_beat_index"] - (8 / 12 * 100)) < 0.01)
check("[7g] worst_pct is the single MOST NEGATIVE worst_drawdown_pct in the group (-40%, "
      "not an average)", big_agg["worst_pct"] == -40.0)
check("[7h] pct_lost_20 counts positions with return_pct <= -20% (4 of 12)",
      abs(big_agg["pct_lost_20"] - (4 / 12 * 100)) < 0.01)
check("[7i] volatility_pct is 0.0 (never NaN/crash) when every position has the identical "
      "return", sse.aggregate_table(
          [{"return_pct": 10.0, "index_return_pct": None, "worst_drawdown_pct": 0.0}] * 3
      )["volatility_pct"] == 0.0)

_mixed_index = [
    {"return_pct": 10.0, "index_return_pct": 5.0, "worst_drawdown_pct": -1.0},
    {"return_pct": 20.0, "index_return_pct": None, "worst_drawdown_pct": -1.0},
]
mixed_agg = sse.aggregate_table(_mixed_index)
check("[7j] a position with NO index_return_pct (benchmark side incomplete) is excluded "
      "from vs_index_pct/pct_beat_index math but still counted in companies/avg_return",
      mixed_agg["companies"] == 2 and mixed_agg["avg_return_pct"] == 15.0
      and mixed_agg["vs_index_pct"] == 5.0)


# ======================================================================
# PART 8: the 7 table-builder functions
# ======================================================================
print()
print("PART 8: the 7 scorecard tables")


def _enrich(position, return_pct=10.0, index_return_pct=5.0, worst=-5.0):
    return {"position": position, "return_pct": return_pct,
            "index_return_pct": index_return_pct, "worst_drawdown_pct": worst}


_pos_1of6 = {"signal_count": 1, "entry_top20_tabs": [], "entry_market": "USA",
             "entry_date": "2025-01-01", "still_in_top200": True,
             "entry_estimate_revision_direction": None}
_pos_4of6 = {"signal_count": 5, "entry_top20_tabs": ["USA"], "entry_market": "Australia",
             "entry_date": "2024-06-01", "still_in_top200": False,
             "entry_estimate_revision_direction": "up"}
_enriched_positions = [_enrich(_pos_1of6), _enrich(_pos_4of6, return_pct=-25.0, worst=-30.0)]

t1 = sse.table_by_signal_count_buckets(_enriched_positions)
check("[8a] Table 1 (signal count buckets): a signal_count=1 position lands in bucket '1', "
      "a signal_count=5 position lands in bucket '4+'",
      t1["1"]["companies"] == 1 and t1["4+"]["companies"] == 1 and t1["2"]["companies"] == 0)

t2 = sse.table_by_individual_signal(_enriched_positions)
check("[8b] Table 2 (each signal on its own) has exactly 6 rows (one per signal)",
      len(t2) == 6)

_pos_with_sig = dict(_pos_1of6)
_pos_with_sig["sig_quality_on_sale"] = True
t2b = sse.table_by_individual_signal([_enrich(_pos_with_sig)])
check("[8c] Table 2's 'Quality on sale' row includes only positions whose OWN entry-night "
      "flag was true", t2b["Quality on sale"]["companies"] == 1)

t3 = sse.table_by_top20_tab(_enriched_positions)
check("[8d] Table 3 (by Top 20 tab) uses each position's ENTRY-night tabs, not any later "
      "night's membership", "USA" in t3 and t3["USA"]["companies"] == 1)

t4 = sse.table_by_market(_enriched_positions)
check("[8e] Table 4 (by market) splits USA vs Australia correctly",
      t4["USA"]["companies"] == 1 and t4["Australia"]["companies"] == 1)

t5 = sse.table_by_entry_year(_enriched_positions)
check("[8f] Table 5 (by entry year) splits 2025 vs 2024",
      t5["2025"]["companies"] == 1 and t5["2024"]["companies"] == 1)

t6 = sse.table_by_still_in_top200(_enriched_positions)
check("[8g] Table 6 (still in vs dropped out) splits by the CURRENT still_in_top200 flag",
      t6["Still in Top 200"]["companies"] == 1 and t6["Dropped out"]["companies"] == 1)

t7 = sse.table_by_estimate_direction(_enriched_positions)
check("[8h] Table 7 (by estimate direction) puts the 'up' position in 'Up' and leaves "
      "the no-data position out of all 3 rows",
      t7["Up"]["companies"] == 1 and t7["Flat"]["companies"] == 0 and t7["Down"]["companies"] == 0)
check("[8i] Table 7's 3 rows (Up/Flat/Down) never double-count a position",
      t7["Up"]["companies"] + t7["Flat"]["companies"] + t7["Down"]["companies"] == 1)


# ======================================================================
# PART 9: signal_scorecard_job - nightly orchestration
# ======================================================================
print()
print("PART 9: nightly job - position creation, pricing, membership")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task121d_job_test_")
import importlib  # noqa: E402
importlib.reload(srs)
importlib.reload(sss)

srs.save_signal_record("2026-01-10", "NEWCO", "USA", "full", _signal_row(
    quality_on_sale=True, price=50.0, currency="USD", market="USA"))
created = ssj.create_new_positions("2026-01-10", log=lambda *a: None)
check("[9a] create_new_positions() opens exactly 1 position for 1 new ticker shown tonight",
      created == 1)
pos_newco = sss.get_position("NEWCO")
check("[9b] the new position's entry price/currency/market come straight from tonight's "
      "signal_record row (50.0/USD/USA)",
      pos_newco["entry_price"] == 50.0 and pos_newco["entry_currency"] == "USD")

# Re-run the SAME night - idempotent, no 2nd position.
created_again = ssj.create_new_positions("2026-01-10", log=lambda *a: None)
check("[9c] re-running create_new_positions() for the SAME night creates nothing new "
      "(idempotent)", created_again == 0)

# A ticker shown tonight but with NO price yet (missing_reason) never opens a position.
srs.save_signal_record("2026-01-10", "NOPRICE", "USA", "full", {
    "top200_member": True, "price": None, "missing_reason": {"price": "pending"},
})
created_noprice = ssj.create_new_positions("2026-01-10", log=lambda *a: None)
check("[9d] a ticker with no usable price yet tonight does NOT get a position opened",
      created_noprice == 0 and sss.get_position("NOPRICE") is None)

# Pricing: NEWCO already has tonight's (2026-01-10) price from signal_record - should be
# picked up without any fallback network call.
with mock.patch("signal_scorecard_job._fallback_price") as mock_fallback:
    stats = ssj.update_prices_and_membership("2026-01-10", log=lambda *a: None)
    check("[9e] update_prices_and_membership() prices NEWCO from tonight's signal_record "
          "row with ZERO fallback network calls", stats["priced_from_record"] >= 1
          and mock_fallback.call_count == 0)
check("[9f] NEWCO's own price_series() now has a 2026-01-10 row with the right price",
      any(d == "2026-01-10" and p == 50.0 for d, p in sss.price_series("NEWCO")))
check("[9g] NEWCO is marked still_in_top200=True (it WAS in tonight's shown set)",
      sss.get_position("NEWCO")["still_in_top200"] is True)

# A LATER night: NEWCO drops out of Top 200 (no signal_record row at all for it tonight,
# ex-member follow-up window not yet active in this synthetic test) - falls back.
with mock.patch("signal_scorecard_job._fallback_price", return_value=48.0) as mock_fallback:
    stats2 = ssj.update_prices_and_membership("2026-01-11", log=lambda *a: None)
    check("[9h] on a night NEWCO has NO signal_record row, its price is fetched via the "
          "fallback path", mock_fallback.called)
check("[9i] NEWCO's price history now includes the fallback-fetched 2026-01-11 price (48.0)",
      any(d == "2026-01-11" and p == 48.0 for d, p in sss.price_series("NEWCO")))
check("[9j] NEWCO is now marked still_in_top200=False (absent from the 2026-01-11 shown set)",
      sss.get_position("NEWCO")["still_in_top200"] is False)

# copy_index_prices: pre-seed a signal_record_index_close value, confirm it's copied.
srs.save_index_close("2026-01-12", "USA", "^GSPC", 4700.0)
copied = ssj.copy_index_prices("2026-01-12", log=lambda *a: None)
check("[9k] copy_index_prices() copies the USA index close signal_record already fetched "
      "tonight into the scorecard's own 10-year table",
      copied >= 1 and sss.index_price_series("USA", "2026-01-12", "2026-01-12")
      == [("2026-01-12", 4700.0)])

# run_nightly_scorecard_update: the single entry point, end to end.
srs.save_signal_record("2026-01-13", "FULLRUN", "USA", "full", _signal_row(price=75.0))
srs.save_index_close("2026-01-13", "USA", "^GSPC", 4710.0)
result = ssj.run_nightly_scorecard_update("2026-01-13", log=lambda *a: None)
check("[9l] run_nightly_scorecard_update() opens FULLRUN as a new position and returns a "
      "dict with every expected key", result["new_positions"] == 1
      and "priced_from_record" in result and "index_prices_copied" in result)
check("[9m] after the full nightly run, FULLRUN has both a position AND a priced-in "
      "2026-01-13 price row", sss.get_position("FULLRUN") is not None
      and any(d == "2026-01-13" for d, p in sss.price_series("FULLRUN")))


# ======================================================================
# PART 10: synthetic 3-year fixture - every table produces real rows
# ======================================================================
print()
print("PART 10: synthetic 3-year fixture (end-to-end, every table)")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task121d_3yr_test_")
importlib.reload(srs)
importlib.reload(sss)

import datetime as _dt  # noqa: E402

_START = _dt.date(2023, 1, 2)
_MARKETS = ["USA", "Australia"]
_TICKERS = []
for i in range(24):
    market = _MARKETS[i % 2]
    tk = f"SYN{i:02d}"
    _TICKERS.append((tk, market))

# Seed a 3-year monthly index series for both markets.
_d = _START
while _d <= _dt.date(2026, 1, 2):
    for m_i, market in enumerate(_MARKETS):
        base = 1000.0 if market == "USA" else 2000.0
        close = base * (1.0 + 0.01 * ((_d.year - 2023) * 12 + _d.month))
        sss.append_index_price(market, _d.strftime("%Y-%m-%d"), close)
    _d = (_d.replace(day=1) + _dt.timedelta(days=32)).replace(day=2)

# Seed each ticker: entry at a staggered month in 2023, monthly prices for up to 3 years,
# varied signal profiles and outcomes (some winners, some losers, some that drop out).
for i, (tk, market) in enumerate(_TICKERS):
    entry_month_offset = i % 12
    entry_date = (_START.replace(day=2) + _dt.timedelta(days=31 * entry_month_offset)).replace(day=2)
    entry_date_str = entry_date.strftime("%Y-%m-%d")
    entry_price = 10.0 + i
    row = _signal_row(
        top20_tabs=[market] if i % 3 == 0 else [],
        quality_on_sale=(i % 4 == 0),
        rising_stars=(i % 5 == 0),
        temp_setback_colour="green" if i % 6 == 0 else None,
        cyclical_gems_pass=(i % 7 == 0),
        estimate_revision_direction=["up", "flat", "down"][i % 3],
        price=entry_price, currency="USD" if market == "USA" else "AUD", market=market,
    )
    srs.save_signal_record(entry_date_str, tk, market, "full", row)
    ssj.create_new_positions(entry_date_str, log=lambda *a: None)
    # Monthly price walk for 36 months (winners trend up, losers trend down/volatile).
    price = entry_price
    d = entry_date
    for month_n in range(36):
        d = (d.replace(day=1) + _dt.timedelta(days=32)).replace(day=2)
        if d > _dt.date(2026, 1, 2):
            break
        drift = 0.03 if i % 2 == 0 else -0.02
        price = max(0.5, price * (1.0 + drift))
        sss.append_price(tk, d.strftime("%Y-%m-%d"), price)
    # Half the tickers "drop out" (still_in_top200 False) at the end.
    sss.update_still_in_top200(tk, i % 2 == 0, "2026-01-02")

_positions = sss.all_positions()
check("[10a] all 24 synthetic positions were created exactly once each",
      len(_positions) == 24)

_as_of = "2026-01-02"
_enriched_3y = []
for pos in _positions:
    if not sse.period_eligible(pos["entry_date"], _as_of, "2y"):
        continue
    prices = sss.price_series(pos["ticker"])
    ret = sse.compute_position_period_return(pos["entry_price"], prices, pos["entry_date"], "2y")
    if ret is None:
        continue
    idx_prices = sss.index_price_series(pos["entry_market"])
    idx_ret = sse.compute_index_period_return(idx_prices, pos["entry_date"], "2y")
    _enriched_3y.append({"position": pos, "return_pct": ret["return_pct"],
                          "index_return_pct": idx_ret, "worst_drawdown_pct": ret["worst_drawdown_pct"]})

check("[10b] at least some of the 24 synthetic positions are 2y-eligible as of 2026-01-02",
      len(_enriched_3y) > 0)

_t1 = sse.table_by_signal_count_buckets(_enriched_3y)
_t2 = sse.table_by_individual_signal(_enriched_3y)
_t3 = sse.table_by_top20_tab(_enriched_3y)
_t4 = sse.table_by_market(_enriched_3y)
_t5 = sse.table_by_entry_year(_enriched_3y)
_t6 = sse.table_by_still_in_top200(_enriched_3y)
_t7 = sse.table_by_estimate_direction(_enriched_3y)
check("[10c] every one of the 7 table-builder functions runs end-to-end over the synthetic "
      "3-year fixture without raising, and each produces at least one row with companies > 0",
      all(any(row["companies"] > 0 for row in table.values())
          for table in (_t1, _t2, _t3, _t4, _t5, _t6, _t7)))
check("[10d] Table 4 (by market) has BOTH USA and Australia rows from this fixture",
      "USA" in _t4 and "Australia" in _t4
      and _t4["USA"]["companies"] > 0 and _t4["Australia"]["companies"] > 0)
check("[10e] Table 6 (still in / dropped out) has positions in BOTH rows",
      _t6["Still in Top 200"]["companies"] > 0 and _t6["Dropped out"]["companies"] > 0)


# ======================================================================
# PART 11: estimated_table_size_bytes() - never raises
# ======================================================================
print()
print("PART 11: estimated_table_size_bytes()")

size = sss.estimated_table_size_bytes()
check("[11a] estimated_table_size_bytes() returns a positive int for a populated DB",
      isinstance(size, int) and size > 0)


# ======================================================================
# PART 12: scheduler_engine.py wiring - own hour/lock/attempts-cap,
# called right after signal_record on the SAME tick, never runs in
# tests.
# ======================================================================
print()
print("PART 12: scheduler_engine.py wiring")

import inspect  # noqa: E402
import scheduler_engine as sched  # noqa: E402

_loop_src = inspect.getsource(sched._loop)
check("[12a] _run_signal_scorecard_job_if_due() is called from INSIDE _loop(), right after "
      "_run_signal_record_job_if_due() (same tick, so it always sees tonight's freshly-"
      "written signal_record rows), and before _run_signal_cohort_job_if_due()",
      _loop_src.index("_run_signal_record_job_if_due(state, now, cfg, log, log_error=_log_error)")
      < _loop_src.index("_run_signal_scorecard_job_if_due(state, now, cfg, log, log_error=_log_error)")
      < _loop_src.index("_run_signal_cohort_job_if_due(state, now, cfg, log, log_error=_log_error)"))

_job_src = inspect.getsource(sched._run_signal_scorecard_job_if_due)
check("[12b] _run_signal_scorecard_job_if_due() has its own lock name 'signal_scorecard', "
      "never colliding with 'signal_record'/'signal_cohort'/'insider_backfill'",
      '_acquire_job_lock("signal_scorecard", log)' in _job_src
      and '_release_job_lock("signal_scorecard")' in _job_src)
check("[12c] last_signal_scorecard_date is set ONLY after the job call succeeds (restart-"
      "safe, same ordering as every other nightly job's own Director fix)",
      _job_src.index("signal_scorecard_job.run_nightly_scorecard_update")
      < _job_src.index('state["last_signal_scorecard_date"] = today'))
check("[12d] calls the keep-going nightly update function (never a stub)",
      "signal_scorecard_job.run_nightly_scorecard_update" in _job_src)

check("[12e] signal_scorecard_hour is a real _cfg() key, env-overridable, SAME default hour "
      "as signal_record_hour (03:00 UTC) so it runs on the same tick",
      "signal_scorecard_hour" in inspect.getsource(sched._cfg)
      and "SIGNAL_SCORECARD_UTC_HOUR" in inspect.getsource(sched._cfg))

check("[12f] 'signal_scorecard' is registered in _INTERRUPTIBLE_JOB_NAMES",
      "signal_scorecard" in sched._INTERRUPTIBLE_JOB_NAMES)
check("[12g] 'signal_scorecard' is registered in _INTERRUPTED_JOB_ATTEMPTS_KEY",
      sched._INTERRUPTED_JOB_ATTEMPTS_KEY.get("signal_scorecard") == "signal_scorecard_attempts")

with mock.patch.dict(os.environ, {"SCHEDULER_ENABLED": "false"}):
    _cfg_test = sched._cfg()
    check("[12h] signal_scorecard_hour resolves to a real int under the test-stub cfg (never "
          "crashes _interrupted_job_next_run_hour_minute())",
          isinstance(sched._interrupted_job_next_run_hour_minute(
              "signal_scorecard", _cfg_test
          ), tuple))

check("[12i] NEVER RUNS IN TESTS: the scheduler is disabled under SCHEDULER_ENABLED=false "
      "(same env-flag convention every other job in this test-stub process relies on) - "
      "_run_signal_scorecard_job_if_due() itself is only ever called from inside _loop()'s "
      "own cfg['enabled'] gate, same as every other nightly job",
      "if cfg[\"enabled\"]:" in _loop_src)


# ======================================================================
# PART 13: db_backup_engine.py classification
# ======================================================================
print()
print("PART 13: db_backup_engine.py classification")

import db_backup_engine as dbe  # noqa: E402

check("[13a] all 3 new tables are classified as HISTORY (real to lose, same bucket as "
      "signal_record)",
      all(t in dbe.BACKUP_TABLES["HISTORY"] for t in
          ("signal_scorecard_position", "signal_scorecard_price", "signal_scorecard_index_price")))


# ======================================================================
# PART 14: app.py wiring - owner-only gate, page registration, admin
# job-name display.
# ======================================================================
print()
print("PART 14: app.py wiring")

import app as _app  # noqa: E402

_nav_src_app = inspect.getsource(_app._render_app_nav_items)
check("[14a] the desktop 'More' menu gates the Signal scorecard entry on "
      "SIGNAL_SCORECARD_PUBLIC or owner",
      "signal_scorecard_render.SIGNAL_SCORECARD_PUBLIC" in _nav_src_app
      and '"signal_scorecard"' in _nav_src_app)

_mobile_src_app = inspect.getsource(_app._render_mobile_bottom_nav)
check("[14b] the mobile 'More' sheet ALSO gates its own Signal scorecard entry the same way",
      "signal_scorecard_render.SIGNAL_SCORECARD_PUBLIC" in _mobile_src_app
      and '"signal_scorecard"' in _mobile_src_app)

check("[14c] PG_SIGNAL_SCORECARD is a real st.Page object (same type as PG_INDUSTRIES)",
      type(_app.PG_SIGNAL_SCORECARD) is type(_app.PG_INDUSTRIES))

with open(_app.__file__) as f:
    _main_src_app = f.read()
check("[14d] PG_SIGNAL_SCORECARD is registered at url_path 'signal-scorecard' wrapping "
      "page_signal_scorecard",
      'url_path="signal-scorecard"' in _main_src_app
      and "page_signal_scorecard" in _main_src_app)
check("[14e] PG_SIGNAL_SCORECARD is actually included in the st.navigation() page list",
      "PG_SIGNAL_SCORECARD" in _main_src_app.split("_nav = st.navigation(")[1].split(")")[0])

_page_src_app = inspect.getsource(_app.page_signal_scorecard)
check("[14f] page_signal_scorecard() carries its OWN independent SIGNAL_SCORECARD_PUBLIC/"
      "owner check (reachable by direct URL like any other st.Page, so the gate can't live "
      "only in whether a nav button is shown)",
      "signal_scorecard_render.SIGNAL_SCORECARD_PUBLIC" in _page_src_app
      and "ai_gate.is_owner" in _page_src_app)
import signal_scorecard_render as ssr  # noqa: E402
check("[14g] signal_scorecard_render.SIGNAL_SCORECARD_PUBLIC defaults to False (owner-only) "
      "when the env var is unset",
      ssr._truthy(None) is False)

check("[14h] the admin Nightly jobs table has a real display name for 'signal_scorecard'",
      "signal_scorecard" in _app._ADMIN_JOB_LABELS)


print()
print(f"TASK 121D SIGNAL SCORECARD RESULTS: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
