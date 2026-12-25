"""
TASK 107 (Director-directed, 19 Dec 2026) - industries_job.py, the
weekly orchestration layer (classification + the fixed-rule label job
+ the USA fund cross-check) sitting on top of industries_engine.py's
pure functions.

Uses a temp RAILWAY_VOLUME_MOUNT_PATH (shared by scan_store.py,
industry_store.py and industries_store.py, same convention every
other *_store.py module uses) so this never touches the real site's
own data. The fund cross-check's one real Yahoo call is mocked - no
network access here.

Run: python3 tests/test_director_task107_industries_job.py
"""
import datetime
import importlib
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


_TMP = tempfile.mkdtemp()
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TMP

import scan_store
import industry_store
import industries_store
import industries_config as ic
import industries_engine as ie
import industries_job as ij

for mod in (scan_store, industry_store, industries_store):
    importlib.reload(mod)
importlib.reload(ij)

D0 = datetime.date(2026, 1, 2)


def make_closes(n_weeks, weekly_return, start_price=100.0):
    out = []
    price = start_price
    for i in range(n_weeks):
        out.append((D0 + datetime.timedelta(weeks=i), price))
        price *= (1.0 + weekly_return)
    return out


# ======================================================================
# PART 1: classified_companies() - fixed list, Yahoo name, Foreign
# US-listed override, fund/Japan exclusion.
# ======================================================================
print("PART 1: classified_companies()")

scan_store.save_scan("ASX 200", [
    {"Ticker": "CBA.AX", "Company Name": "CommBank", "Is Fund": False, "Quality": 90, "MOS %": 5.0},
    {"Ticker": "VAS.AX", "Company Name": "Vanguard ETF", "Is Fund": True, "Quality": None, "MOS %": None},
], "test")
scan_store.save_scan("S&P 500", [
    {"Ticker": "XOM", "Company Name": "ExxonMobil", "Is Fund": False, "Quality": 70, "MOS %": 10.0},
    {"Ticker": "CRWD", "Company Name": "CrowdStrike", "Is Fund": False, "Quality": 80, "MOS %": -5.0},
    {"Ticker": "SHOP", "Company Name": "Shopify", "Is Fund": False, "Quality": 75, "MOS %": 2.0},
], "test")
scan_store.save_scan("Nikkei 225", [
    {"Ticker": "7203.T", "Company Name": "Toyota", "Is Fund": False, "Quality": 60, "MOS %": 8.0},
], "test")
scan_store.save_scan("Foreign US-listed", [
    {"Ticker": "SHOP", "Company Name": "Shopify", "Home Country": "Canada"},
], "test")

industry_store.learn("CBA.AX", "Banks - Diversified")
industry_store.learn("XOM", "Oil & Gas Integrated")
# CRWD has no stored Yahoo industry at all yet - the fixed ticker list
# (industries_config.INDUSTRY_FIXED_TICKERS) must still classify it.
industry_store.learn("SHOP", "Internet Content & Information")

companies = ij.classified_companies()
check("[1a] a real bank (exact Yahoo name) classifies correctly",
      companies.get("CBA.AX") == {"company_name": "CommBank", "industry_key": "banks",
                                   "universe": "australia", "quality": 90, "mos_pct": 5.0})
check("[1b] a fixed-ticker-list company (CRWD, no stored Yahoo industry) still classifies",
      companies.get("CRWD", {}).get("industry_key") == "cybersecurity")
check("[1c] a fund (Is Fund=True) is excluded entirely", "VAS.AX" not in companies)
check("[1d] a Japan-suffixed ticker is excluded entirely (classify_universe returns None)",
      "7203.T" not in companies)
check("[1e] a Foreign US-listed scan member overrides USA classification",
      companies.get("SHOP", {}).get("universe") == "foreign_us_listed")


# ======================================================================
# PART 2: gap_report() - unmapped Yahoo industries, by universe.
# ======================================================================
print("PART 2: gap_report()")

scan_store.save_scan("ASX 300", [
    {"Ticker": "WEIRD.AX", "Company Name": "Weird Co", "Is Fund": False},
], "test")
industry_store.learn("WEIRD.AX", "Some Brand New Yahoo Industry")
gaps = ij.gap_report()
check("[2a] an unmapped Yahoo industry string shows up in the gap report",
      "Some Brand New Yahoo Industry" in gaps)
check("[2b] its count is attributed to the right universe",
      gaps.get("Some Brand New Yahoo Industry", {}).get("australia") == 1)
check("[2c] a CLASSIFIED company (CBA.AX) never shows up in the gap report at all",
      "Banks - Diversified" not in gaps)


# ======================================================================
# PART 3: run_weekly_label_job() - full pipeline, every cell saved.
# ======================================================================
print("PART 3: run_weekly_label_job()")

# TASK 107B (25 Dec 2026): "Banks - Diversified" and "Banks - Regional"
# are now TWO separate site industries ("banks" and "regional_banks" -
# see industries_config.py's own docstring) rather than one lumped
# "banks" industry, so this fixture's 5 synthetic regional banks land
# in "regional_banks", not "banks" (which still only has CBA.AX from
# PART 1's own "Banks - Diversified" fixture - 1 company, too few for
# a label on its own). 5 banks in Australia with 80 weeks of sustained
# uptrend is enough for a real label on "regional_banks"; everything
# else in this fixture world has 0 companies.
scan_store.save_scan("ASX 50", [
    {"Ticker": f"BANK{i}.AX", "Company Name": f"Bank {i}", "Is Fund": False, "Quality": 80, "MOS %": 3.0}
    for i in range(5)
], "test")
for i in range(5):
    industry_store.learn(f"BANK{i}.AX", "Banks - Regional")
    industries_store.save_weekly_closes(f"BANK{i}.AX", make_closes(80, 0.01))

summary = ij.run_weekly_label_job(now=datetime.datetime(2030, 1, 1, tzinfo=datetime.timezone.utc))
check("[3a] every (industry, universe) cell is covered (148 x 6)",
      summary["cells"] == len(ic.INDUSTRIES_BY_KEY) * len(ic.UNIVERSES))
check("[3b] at least the Australia/Regional banks cell got a real label", summary["labeled"] >= 1)
check("[3c] no cell crashed", summary["failed"] == 0)

regional_banks_au = industries_store.get_industry_result("regional_banks", "australia")
check("[3d] the Australia/Regional banks result was actually persisted with a real label",
      regional_banks_au is not None and regional_banks_au["label"] in ("Short bull", "Long bull"))
check("[3d2] the Australia/Banks (Diversified) cell has only CBA.AX (1 company) - too few for a label",
      industries_store.get_industry_result("banks", "australia") is not None
      and industries_store.get_industry_result("banks", "australia")["reason"] == "too_few_companies")
check("[3e] a cell with zero companies is still saved (as too_few_companies, not left stale/missing)",
      industries_store.get_industry_result("banks", "uk") is not None
      and industries_store.get_industry_result("banks", "uk")["reason"] == "too_few_companies")

line_hist = industries_store.get_line_history("regional_banks", "australia")
check("[3f] the Australia/Regional banks line history was saved too", len(line_hist) > 0)

membership = industries_store.get_membership("regional_banks", "australia")
by_ticker = {m["ticker"]: m for m in membership}
check("[3g] the Australia/Regional banks membership roster was saved with the right fields "
      "(the 5 synthetic BANKn.AX companies)",
      len(membership) == 5 and by_ticker["BANK0.AX"]["company_name"] == "Bank 0"
      and by_ticker["BANK0.AX"]["quality"] == 80)
check("[3g2] CBA.AX (Banks - Diversified) is in 'banks' membership, NOT 'regional_banks'",
      industries_store.get_membership("banks", "australia") == [{
          "ticker": "CBA.AX", "company_name": "CommBank", "quality": 90, "mos_pct": 5.0,
      }] and "CBA.AX" not in by_ticker)
check("[3h] a cell with zero companies has an empty membership roster",
      industries_store.get_membership("banks", "uk") == [])


# ======================================================================
# PART 3b (TASK 107 Director fix, 20 Dec 2026): a weekday run saves
# NOTHING from a part (not yet completed) week - exercised at the
# real save-path level (industries_store), not just the pure engine.
# ======================================================================
print("PART 3b: completed-weeks-only, at the save-path level (admin 'Calculate labels now')")

scan_store.save_scan("Nasdaq 100", [
    {"Ticker": f"CHIP{i}.AX2", "Company Name": f"Chip {i}", "Is Fund": False, "Quality": 70, "MOS %": 4.0}
    for i in range(5)
], "test")
for i in range(5):
    industry_store.learn(f"CHIP{i}.AX2", "Semiconductors")
    industries_store.save_weekly_closes(f"CHIP{i}.AX2", make_closes(80, 0.01))

last_week_ending = make_closes(80, 0.01)[-1][0]
last_saturday_dt = datetime.datetime.combine(
    last_week_ending - datetime.timedelta(days=1), datetime.time(23, 0), tzinfo=datetime.timezone.utc)
a_weekday_dt = last_saturday_dt - datetime.timedelta(days=4)  # a Tuesday, mid the still-running week

ij.run_weekly_label_job(now=a_weekday_dt)
weekday_result = industries_store.get_industry_result("semiconductors", "usa")
weekday_line = industries_store.get_line_history("semiconductors", "usa")

ij.run_weekly_label_job(now=last_saturday_dt)
saturday_result = industries_store.get_industry_result("semiconductors", "usa")
saturday_line = industries_store.get_line_history("semiconductors", "usa")

check("[3b-i] a run exactly on the final week's own Saturday saves that week (longer line)",
      len(saturday_line) > len(weekday_line))
check("[3b-ii] a WEEKDAY run (mid the still-running week) saves a result built from one FEWER "
      "completed week than the Saturday run - the part week never reaches the saved label at all",
      len(weekday_line) == len(saturday_line) - 1)
check("[3b-iii] the weekday run's own saved n_companies/label reflect only completed weeks, "
      "never a mid-week change the Saturday run didn't also see",
      weekday_result["n_companies"] == saturday_result["n_companies"])


# ======================================================================
# PART 4: run_fund_cross_check() - mocked yf.download, no network.
# ======================================================================
print("PART 4: run_fund_cross_check()")


class _FakeSeries:
    def __init__(self, values):
        self._values = values

    def tolist(self):
        return self._values

    def __iter__(self):
        return iter(self._values)


class _FakeFrame:
    """Enough of a pandas DataFrame's own interface for
    _closes_from_fund_df() to work against - .empty, "Close" in cols,
    .dropna(), .index, ["Close"]."""
    def __init__(self, dates, closes):
        self._dates = dates
        self._closes = closes
        self.columns = ["Close"]
        self.empty = len(dates) == 0
        self.index = dates

    def dropna(self, subset=None):
        return self

    def __getitem__(self, key):
        if key == "Close":
            return _FakeSeries(self._closes)
        raise KeyError(key)

    def __iter__(self):
        return iter(self._dates)


fake_dates, fake_closes = zip(*make_closes(80, 0.01))
fake_fund_df = _FakeFrame(list(fake_dates), list(fake_closes))


def _fake_download_fund_chunk(tickers):
    return {t: fake_fund_df for t in tickers}


with mock.patch.object(ij, "_download_fund_chunk", _fake_download_fund_chunk):
    fund_result = ij.run_fund_cross_check(now=datetime.datetime(2030, 1, 1, tzinfo=datetime.timezone.utc))

check("[4a] every industry with a named fund appears in the result",
      len(fund_result) == len([i for i in ic.INDUSTRIES if i.get("fund")]))
check("[4b] the 'no fund' industries (e.g. chemicals) never appear", "chemicals" not in fund_result)
check("[4c] the 'banks' fund (KBE) got a real trend label of its own",
      fund_result.get("banks", {}).get("fund_label") in ("Short bull", "Long bull"))
check("[4d] 'agrees' compares the fund's OWN trend against the Australia... wait, USA label "
      "(banks/usa has no companies in this fixture, so agrees is None, not a fabricated True/False)",
      fund_result.get("banks", {}).get("agrees") is None)
check("[4e] run_fund_cross_check() never writes to industries_current (a fund never sets a real "
      "label - banks/usa is still 'too_few_companies' from PART 3's own sweep, untouched by this call)",
      industries_store.get_industry_result("banks", "usa")["reason"] == "too_few_companies")

fc = industries_store.get_fund_check("banks")
check("[4f] the fund cross-check's own result is persisted for the page to read back",
      fc is not None and fc["fund"] == "KBE" and fc["fund_label"] in ("Short bull", "Long bull"))


print(f"\nTASK 107 industries_job RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 107 industries_job FIXTURES PASSED")
