"""
TASK 108B Director fix (23 Dec 2026) - dividend-adjustment bug in the
nightly Temporary Setback price-fall check.

Root cause: support_levels_job.py's _download_chunk() used to call
yf.download(..., auto_adjust=True), so industries_store's own saved
weekly closes (the nightly Step 1 price source) were dividend-adjusted -
a dividend payer's past closes are reduced, understating a real price
fall. 108A's own admin path (temporary_setback._yahoo_daily_closes(),
auto_adjust=False) was never affected - only the nightly path was wrong.

The fix: _download_chunk() now calls auto_adjust=False (raw OHLC + "Adj
Close", same single call, no new Yahoo call); _adjusted_daily_from_raw()
rebuilds the EXACT adjusted frame auto_adjust=True used to return (factor
= Adj Close / Close applied to Open/High/Low, Close = Adj Close), fed
into the UNCHANGED _weekly_bars_from_daily() so support_levels_store/
drop_chip_store/industries_store.save_weekly_closes() stay byte-
identical to before this fix; _weekly_raw_from_daily() resamples the
SAME raw frame's own un-adjusted "Close" column to weekly (last, max)
pairs, saved via temp_setback_store.save_weekly_raw_closes() and fed
into temporary_setback.check()'s extended price_rows (now tolerating
3-tuples: (day_str, close, period_high)).

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task108b_dividend_fix.py
"""
import datetime
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task108b_dividend_fix_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import pandas as pd

import support_levels_job as slj
import support_levels_store as sls
import drop_chip_store as dcs
import industries_store
import temp_setback_store as tss
import temporary_setback as ts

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


def _raw_df_with_dividend(raw_closes, factors, start="2023-01-02"):
    """One row per week (distinct calendar weeks via a 7-day step), flat
    Open=High=Low=Close=raw_closes[i] for simplicity, Adj Close =
    raw_closes[i] * factors[i] - a clean, independently-checkable
    reconstruction of what a real dividend-adjusted series looks like."""
    n = len(raw_closes)
    dates = pd.date_range(start, periods=n, freq="7D")
    adj = [c * f for c, f in zip(raw_closes, factors)]
    return pd.DataFrame({
        "Open": raw_closes, "High": raw_closes, "Low": raw_closes,
        "Close": raw_closes, "Adj Close": adj, "Volume": [1000] * n,
    }, index=dates)


# ======================================================================
# PART 1: _adjusted_daily_from_raw() reconstructs the SAME adjusted
# frame auto_adjust=True used to return - independently-computed
# expectation, not derived via the function under test.
# ======================================================================
print("PART 1: _adjusted_daily_from_raw() byte-identical reconstruction")

raw_closes_1 = [100.0, 90.0, 80.0, 70.0, 65.0]
factors_1 = [0.75, 0.80, 0.85, 0.95, 1.0]
raw_df_1 = _raw_df_with_dividend(raw_closes_1, factors_1)

adjusted_1 = slj._adjusted_daily_from_raw(raw_df_1)

expected_close_1 = [c * f for c, f in zip(raw_closes_1, factors_1)]
check("[1a] adjusted Close == raw Close * factor (== Adj Close) for every row",
      list(adjusted_1["Close"]) == expected_close_1)
check("[1b] adjusted Open/High/Low scaled by the SAME per-row factor",
      list(adjusted_1["Open"]) == expected_close_1
      and list(adjusted_1["High"]) == expected_close_1
      and list(adjusted_1["Low"]) == expected_close_1)
check("[1c] raw_df itself is never mutated",
      list(raw_df_1["Close"]) == raw_closes_1)

# No "Adj Close" column (e.g. an already-adjusted frame, or a legacy
# mocked test fixture) -> unchanged, never raises.
plain_df = pd.DataFrame({"Open": [1.0], "High": [1.0], "Low": [1.0], "Close": [1.0]},
                         index=pd.date_range("2024-01-01", periods=1))
check("[1d] a frame with no Adj Close column passes through unchanged",
      slj._adjusted_daily_from_raw(plain_df) is plain_df)
check("[1e] None passes through unchanged", slj._adjusted_daily_from_raw(None) is None)


# ======================================================================
# PART 2: _weekly_raw_from_daily() - "highest daily close of the week"
# is the max of that week's own RAW closes, not the last one.
# ======================================================================
print("PART 2: _weekly_raw_from_daily() last vs highest-within-week")

# Two real daily rows inside the SAME calendar week: a mid-week peak of
# 120, closing the week lower at 110 - the "highest" must be 120, not 110.
multi_day = pd.DataFrame(
    {"Open": [110.0, 100.0], "High": [122.0, 112.0], "Low": [108.0, 98.0],
     "Close": [120.0, 110.0], "Adj Close": [120.0, 110.0], "Volume": [10, 10]},
    index=pd.to_datetime(["2024-03-04", "2024-03-07"]),  # same ISO week
)
dates, raw_last, raw_high = slj._weekly_raw_from_daily(multi_day, "TEST", 110.0)
check("[2a] exactly one weekly bar for the two same-week rows", len(dates) == 1)
check("[2b] raw_last_close is the LAST day's close (110), not the peak",
      raw_last == [110.0])
check("[2c] raw_highest_close is the week's own peak CLOSE (120), not the High column (122)",
      raw_high == [120.0])

check("[2d] None/empty/missing Close -> ([],[],[]), never raises",
      slj._weekly_raw_from_daily(None, "TEST", 110.0) == ([], [], [])
      and slj._weekly_raw_from_daily(pd.DataFrame(), "TEST", 110.0) == ([], [], []))


# ======================================================================
# PART 3: full-pipeline byte-identical check - support_levels_store,
# drop_chip_store, and industries_store.get_weekly_closes() must be
# IDENTICAL before vs after this fix, for a plain ticker AND a .L
# ticker, on a dividend-bearing fixture.
# ======================================================================
print("PART 3: support_levels/drop_chip/industries byte-identical on fixtures")

# 60 weekly rows (~1 year, comfortably over SUPPORT_LEVELS_MIN_WEEKLY_BARS),
# a clean declining-then-recovering shape with a real dividend factor.
n = 60
raw_closes_3 = [100.0 - 0.5 * i if i <= 40 else 80.0 + 0.3 * (i - 40) for i in range(n)]
factors_3 = [0.85 + 0.15 * (i / (n - 1)) for i in range(n)]  # 0.85 -> 1.0
raw_df_plain = _raw_df_with_dividend(raw_closes_3, factors_3, start="2023-01-02")

# Independently-computed expectation (plain pandas arithmetic, NOT via
# _adjusted_daily_from_raw()): this is what auto_adjust=True always
# returned, and what the OLD code path fed straight into _weekly_bars_
# from_daily() unchanged.
expected_adjusted = raw_df_plain.copy()
for col in ("Open", "High", "Low"):
    expected_adjusted[col] = raw_df_plain[col] * raw_df_plain["Adj Close"] / raw_df_plain["Close"]
expected_adjusted["Close"] = raw_df_plain["Adj Close"]
exp_weekly = expected_adjusted.resample("W").agg(
    {"Open": "first", "High": "max", "Low": "min", "Close": "last"}
).dropna(subset=["Close"])
exp_dates = [d.date() for d in exp_weekly.index.to_pydatetime()]
exp_highs = exp_weekly["High"].tolist()
exp_lows = exp_weekly["Low"].tolist()
exp_closes = exp_weekly["Close"].tolist()

import support_levels_engine
import drop_chip_engine
expected_support = support_levels_engine.compute_support_levels(exp_dates, exp_highs, exp_lows, exp_closes)
expected_drop = drop_chip_engine.compute_peak_and_drop(exp_dates, exp_closes, ticker="DIVPLAIN")

with mock.patch.object(slj, "_pool_and_extension_tickers_with_currency",
                        return_value={"DIVPLAIN": {"currency": "USD", "price": raw_closes_3[-1]}}), \
     mock.patch.object(slj, "_download_chunk", return_value={"DIVPLAIN": raw_df_plain}):
    slj.compute_and_store_support_levels_for_pool(log=lambda *a: None)

got_support = sls.get("DIVPLAIN")
got_drop = dcs.get("DIVPLAIN")
got_industries = industries_store.get_weekly_closes("DIVPLAIN")

check("[3a] support_levels_store identical to the independently-computed expectation",
      got_support is not None
      and got_support.get("support_price") == expected_support.get("support_price")
      and got_support.get("next_support_price") == expected_support.get("next_support_price")
      and got_support.get("lowest_since_price") == expected_support.get("lowest_since_price"))
check("[3b] drop_chip_store identical to the independently-computed expectation",
      got_drop is not None
      and got_drop.get("peak_price") == expected_drop.get("peak_price")
      and got_drop.get("drop_pct") == expected_drop.get("drop_pct"))
check("[3c] industries_store.get_weekly_closes() identical (adjusted) closes",
      [c for _, c in got_industries] == exp_closes)

# .L ticker - same check, with pence-repair in play (reference price in
# GBP, raw closes quoted ~100x too high as if still in pence).
raw_closes_l = [c * 100.0 for c in raw_closes_3]  # pence-shaped
raw_df_l = _raw_df_with_dividend(raw_closes_l, factors_3, start="2023-01-02")
reference_price_l = raw_closes_3[-1] * factors_3[-1]  # a plausible GBP "current price"

expected_adjusted_l = raw_df_l.copy()
for col in ("Open", "High", "Low"):
    expected_adjusted_l[col] = raw_df_l[col] * raw_df_l["Adj Close"] / raw_df_l["Close"]
expected_adjusted_l["Close"] = raw_df_l["Adj Close"]
import fundamentals_data
expected_repaired_l = fundamentals_data.repair_mixed_unit_price_dataframe(
    expected_adjusted_l, reference_price_l, ticker="DIVL.L",
)
exp_weekly_l = expected_repaired_l.resample("W").agg(
    {"Open": "first", "High": "max", "Low": "min", "Close": "last"}
).dropna(subset=["Close"])
exp_closes_l = exp_weekly_l["Close"].tolist()

with mock.patch.object(slj, "_pool_and_extension_tickers_with_currency",
                        return_value={"DIVL.L": {"currency": "GBP", "price": reference_price_l}}), \
     mock.patch.object(slj, "_download_chunk", return_value={"DIVL.L": raw_df_l}):
    slj.compute_and_store_support_levels_for_pool(log=lambda *a: None)

got_industries_l = industries_store.get_weekly_closes("DIVL.L")
check("[3d] .L ticker: industries_store weekly closes identical (adjusted + pence-repaired)",
      [c for _, c in got_industries_l] == exp_closes_l)


# ======================================================================
# PART 4: Yahoo call count unchanged - exactly one yf.download() per
# chunk, same as before this fix (no new network call anywhere).
# ======================================================================
print("PART 4: Yahoo call count unchanged")

with mock.patch.object(slj, "_pool_and_extension_tickers_with_currency",
                        return_value={"CALLCOUNT": {"currency": "USD", "price": 70.0}}), \
     mock.patch.object(slj, "_download_chunk", return_value={"CALLCOUNT": raw_df_plain}) as _dl:
    slj.compute_and_store_support_levels_for_pool(log=lambda *a: None)
check("[4a] _download_chunk called exactly once for a ticker with enough weekly bars "
      "(no second call introduced by the raw-closes capture)", _dl.call_count == 1)


# ======================================================================
# PART 5: the dividend payer with a REAL 30% fall - nightly path (RAW
# weekly triples) and 108A's own admin path (auto_adjust=False Yahoo
# call) must both pass check 1, with the fall matching within 1pp -
# and, before this fix's price_rows change, using the OLD 2-tuple
# ADJUSTED series would have FAILED check 1 (demonstrating the bug).
# ======================================================================
print("PART 5: dividend-payer cross-check (nightly RAW path vs 108A admin path)")

as_of = datetime.date(2026, 12, 23)
# 3 years of weekly raw closes: real peak 100 (3y ago) -> latest 65 =
# a true 35% fall. Dividend factor ramps 0.75 (3y ago) -> 1.0 (today),
# so the ADJUSTED peak (100*0.75=75) vs adjusted latest (65*1.0=65) is
# only a 13.3% fall - well under the 30% threshold.
#
# TASK 108E (25 Dec 2026): the fall is now also required to be LIVE -
# still >=15% below the 1-year high (never a fall that's already
# recovered). Flat at the peak for the first ~2 years, then ALL of the
# 35% decline inside the last 52 weeks (unchanged 3y fall/latest price,
# unchanged dividend-adjustment math below - only WHEN within the 3y
# window the decline happens changes), so the 1-year high is also ~100
# and the 1-year fall is ALSO ~35% - comfortably still "live", not a
# borderline case of the OLD uniform-linear-decline shape (which put
# the 1-year fall at ~15.0%, a coin flip either side of the new cutoff
# depending on exact day-count rounding - not what this test is about).
n5 = 157  # ~3 years of weekly points
_flat_weeks_5 = n5 - 52
raw_closes_5 = [100.0] * _flat_weeks_5 + [100.0 - (35.0 / 51) * i for i in range(52)]
# Factor flat at 0.75 for the same flat-price weeks, then ramps 0.75 ->
# 1.0 over the same last-52-week decline - same two-phase shape as
# raw_closes_5 above, so the adjusted series' own high (100*0.75=75,
# constant for every flat week AND the very start of the decline) vs
# adjusted latest (65*1.0=65) is the SAME 13.3% fall the original
# (single-phase) design produced, regardless of which phase it's
# computed over - the ratio only depends on each phase's own fractional
# position, not its absolute week count.
factors_5 = [0.75] * _flat_weeks_5 + [0.75 + 0.25 * (i / 51) for i in range(52)]
adjusted_closes_5 = [c * f for c, f in zip(raw_closes_5, factors_5)]
dates_5 = pd.date_range("2023-12-25", periods=n5, freq="7D")
day_strs_5 = [d.date().isoformat() for d in dates_5]

# Nightly path: temp_setback_store's own RAW weekly triples (last ==
# highest, since this fixture has exactly one point per week).
raw_rows = list(zip([d.date() for d in dates_5], raw_closes_5, raw_closes_5))
tss.save_weekly_raw_closes("DIVREAL", raw_rows)
weekly_raw = tss.get_weekly_raw_closes_many(["DIVREAL"])["DIVREAL"]

import temp_setback_engine as tse
price_rows_nightly = tse._weekly_raw_closes_as_price_rows(weekly_raw)
# check() also fetches a fundamentals bundle for checks 2-6 - stub it to
# an empty-but-not-financial/fund bundle so this stays a pure price_fall
# comparison, with no real network attempt for a fake "DIVREAL" ticker.
with mock.patch("temporary_setback.fundamentals_data.get_bundle", return_value={"info": {}}):
    result_nightly = ts.check("DIVREAL", as_of=as_of, price_rows=price_rows_nightly)
check("[5a] nightly path (RAW weekly triples): price_fall check PASSES (real 35% fall)",
      result_nightly["checks"]["price_fall"]["pass"] is True)
nightly_fall = result_nightly["checks"]["price_fall"]["fall_from_3y_high_pct"]

# 108A admin path: mock yf.Ticker(...).history() to return the SAME RAW
# daily closes un-adjusted (auto_adjust=False is already what that path
# uses) - never touched by this fix, included here only to cross-check.
class _FakeHistory:
    def __init__(self, df):
        self._df = df

    def history(self, **kwargs):
        return self._df


admin_daily_df = pd.DataFrame({"Close": raw_closes_5}, index=dates_5)
with mock.patch("temporary_setback.yf.Ticker", return_value=_FakeHistory(admin_daily_df)), \
     mock.patch("temporary_setback._score_history_closes", return_value=[]), \
     mock.patch("temporary_setback.fundamentals_data.get_bundle", return_value={"info": {}}):
    result_admin = ts.check("DIVREAL", as_of=as_of)
check("[5b] 108A admin path (own auto_adjust=False Yahoo call): price_fall check ALSO PASSES",
      result_admin["checks"]["price_fall"]["pass"] is True)
admin_fall = result_admin["checks"]["price_fall"]["fall_from_3y_high_pct"]

check("[5c] nightly and admin fall-from-3y-high agree within 1 percentage point",
      abs(nightly_fall - admin_fall) <= 1.0)

# Demonstrate the bug: the OLD 2-tuple behaviour (ADJUSTED closes,
# close doubling as its own high-water-mark) would have FAILED.
old_style_rows = list(zip(day_strs_5, adjusted_closes_5))  # 2-tuples, like before this fix
result_old_buggy = ts._check_price_fall("DIVREAL", as_of, price_rows=old_style_rows)
check("[5d] the OLD (pre-fix) adjusted-close 2-tuple path would have FAILED check 1 "
      "(demonstrates the bug this fix corrects)",
      result_old_buggy["pass"] is False)


print(f"\nTASK 108B dividend-fix RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 108B dividend-fix FIXTURES PASSED")
