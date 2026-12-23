"""
TASK 107 (Director-directed, 19 Dec 2026) - support_levels_job.py's
own industries_store.save_weekly_closes() hook: confirms the SAME
weekly closes are captured with no second download, AND that a
failure inside that capture can NEVER affect support_levels_store or
drop_chip_store - the spec's own explicit "a failure here must never
affect support levels or drop chips" instruction.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task107_support_levels_hook.py
"""
import datetime
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task107_slj_hook_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import pandas as pd

import support_levels_job as slj
import support_levels_store as sls
import drop_chip_store as dcs
import industries_store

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


def _daily_df(closes, start="2024-01-01"):
    dates = pd.date_range(start, periods=len(closes), freq="D")
    return pd.DataFrame({"Open": closes, "High": [c * 1.01 for c in closes],
                          "Low": [c * 0.99 for c in closes], "Close": closes}, index=dates)


# 80 days of daily closes -> comfortably enough weekly bars.
closes = [100.0 + i * 0.1 for i in range(80)]
df = _daily_df(closes)


# ======================================================================
# PART 1: the hook captures the SAME weekly closes, no second download.
# ======================================================================
print("PART 1: industries_store capture, no second download")

with mock.patch.object(slj, "_pool_and_extension_tickers_with_currency",
                        return_value={"TEST.AX": {"currency": "AUD", "price": 110.0}}), \
     mock.patch.object(slj, "_download_chunk", return_value={"TEST.AX": df}) as _dl:
    slj.compute_and_store_support_levels_for_pool(log=lambda *a: None)

check("[1a] support_levels_store got a real entry", sls.get("TEST.AX") is not None)
check("[1b] industries_store ALSO got this ticker's own weekly closes",
      len(industries_store.get_weekly_closes("TEST.AX")) > 0)
check("[1c] _download_chunk was called exactly once for this ticker (no second download for industries)",
      _dl.call_count == 1)


# ======================================================================
# PART 2: a failure inside the industries capture never affects
# support levels or drop chips.
# ======================================================================
print("PART 2: industries capture failure isolation")

with mock.patch.object(slj, "_pool_and_extension_tickers_with_currency",
                        return_value={"TEST2.AX": {"currency": "AUD", "price": 110.0}}), \
     mock.patch.object(slj, "_download_chunk", return_value={"TEST2.AX": df}), \
     mock.patch.object(industries_store, "save_weekly_closes", side_effect=RuntimeError("boom")):
    logged = []
    result = slj.compute_and_store_support_levels_for_pool(log=logged.append)

check("[2a] support levels are STILL computed and saved despite the industries capture crashing",
      sls.get("TEST2.AX") is not None and sls.get("TEST2.AX").get("has_support") is not None
      or sls.get("TEST2.AX") is not None)
check("[2b] drop chips are STILL computed and saved despite the industries capture crashing",
      dcs.get("TEST2.AX") is not None)
check("[2c] the ticker is counted as 'computed', not 'failed', since support levels/drop chips succeeded",
      result["computed"] >= 1 and result["failed"] == 0)
check("[2d] the failure is logged under its own [industries] prefix, naming the ticker",
      any("[industries]" in m and "TEST2.AX" in m for m in logged))


print(f"\nTASK 107 support_levels_hook RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 107 support_levels_hook FIXTURES PASSED")
