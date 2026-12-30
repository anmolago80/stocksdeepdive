"""
TASK 127 PART D (Director-directed, 30 Dec 2026) - 5 fixes to
card_extras_engine.py, from the owner's own 226-company export.

D1. Missing inventory (software/services) treated as 0, not "not
    measurable", when net PP&E/receivables/payables ARE all present.
D2. A figure (main or either half) computed off revenue growth under
    10% is "Not measurable - sales barely grew".
D3. _fixed_costs_label()'s own display mapping - a NEGATIVE incremental
    margin is "Profit fell as sales rose", never "Low".
D4. check_insider_activity()'s US/Form-4 path separates directors/
    officers (main figure) from a 10%-holder-only reporting owner.
D5. A US-listed foreign private issuer (20-F filer) gets no insider
    line at all.

Run: python3 tests/test_director_task127_card_extras_fixes.py
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tempfile
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task127d_test_")

import pandas as pd

import card_extras_engine as cee
import insider_engine
import insider_store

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


_AS_OF = datetime.date(2026, 1, 1)


def _bundle(income_rows, balance_rows, info=None, cols=None, cashflow_rows=None):
    cols = cols or ["2020-12-31", "2021-12-31", "2022-12-31", "2023-12-31", "2024-12-31"]
    income = pd.DataFrame({c: income_rows[i] for i, c in enumerate(cols) if i < len(income_rows)})
    balance = pd.DataFrame({c: balance_rows[i] for i, c in enumerate(cols) if i < len(balance_rows)})
    cashflow = (
        pd.DataFrame({c: cashflow_rows[i] for i, c in enumerate(cols) if i < len(cashflow_rows)})
        if cashflow_rows is not None else None
    )
    return {
        "income": income, "balance": balance, "cashflow": cashflow,
        "income_q": None, "cashflow_q": None, "info": info or {},
    }


# ======================================================================
# PART D1: missing inventory (software/service companies) -> 0, not
# "not measurable". Fixture modeled on the Director's own named
# tickers (ADBE/NOW/UBER/INTU/PEGA): a software company with net PP&E/
# receivables/payables on file, no "Inventory" row at all.
# ======================================================================
print("PART D1: missing inventory -> treated as 0 (ADBE/NOW/UBER/INTU/PEGA-style)")

_sw_income = [{"Total Revenue": 100.0}, {"Total Revenue": 150.0}]
_sw_balance = [
    {"Net PPE": 10.0, "Accounts Receivable": 20.0, "Accounts Payable": 5.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 15.0, "Accounts Receivable": 25.0, "Accounts Payable": 8.0,
     "Goodwill And Other Intangible Assets": 0.0},
]
_sw_bundle = _bundle(_sw_income, _sw_balance, cols=["2020-12-31", "2024-12-31"])
_r = cee.check_capital_to_grow("SWCO", as_of_date=_AS_OF, bundle=_sw_bundle)
check("D1a: a software company missing inventory entirely is still MEASURABLE "
      "(not 'Not measurable - missing inventory')",
      _r["band"] != cee.CAPITAL_NOT_MEASURABLE)
check("D1b: inventory_reported is False", _r["inventory_reported"] is False)
check("D1c: reason records 'no inventory reported'",
      "no inventory reported" in _r["reason"])
check("D1d: NTA uses inventory=0 for every year (NTA = net_ppe + 0 + AR - AP): "
      "earliest NTA=10+0+20-5=25, latest NTA=15+0+25-8=32, delta=7 over "
      "revenue delta=50 -> main_cents ~14.0",
      abs(_r["main_cents"] - 14.0) < 0.1)
check("D1e: each year row's own 'inventory' field reads 0.0, not missing/None",
      all(y["inventory"] == 0.0 for y in _r["years"]))

_missing_ppe_balance = [
    {"Inventory": 5.0, "Accounts Receivable": 20.0, "Accounts Payable": 5.0},
    {"Inventory": 6.0, "Accounts Receivable": 25.0, "Accounts Payable": 8.0},
]
_missing_ppe_bundle = _bundle(_sw_income, _missing_ppe_balance, cols=["2020-12-31", "2024-12-31"])
_r = cee.check_capital_to_grow("NOPPE", as_of_date=_AS_OF, bundle=_missing_ppe_bundle)
check("D1f: missing net PP&E (unlike inventory) STILL makes the whole figure "
      "not measurable - only inventory got the '0' treatment",
      _r["band"] == cee.CAPITAL_NOT_MEASURABLE and "missing net PP&E" in _r["reason"])

_missing_ar_balance = [
    {"Net PPE": 10.0, "Inventory": 1.0, "Accounts Payable": 5.0},
    {"Net PPE": 15.0, "Inventory": 1.0, "Accounts Payable": 8.0},
]
_missing_ar_bundle = _bundle(_sw_income, _missing_ar_balance, cols=["2020-12-31", "2024-12-31"])
_r = cee.check_capital_to_grow("NOAR", as_of_date=_AS_OF, bundle=_missing_ar_bundle)
check("D1g: missing accounts receivable still not measurable",
      _r["band"] == cee.CAPITAL_NOT_MEASURABLE and "missing accounts receivable" in _r["reason"])


# ======================================================================
# PART D2: sales barely grew -> Not measurable (MGX.AX/GWA.AX/PBYI/
# NCK.AX/KGN.AX/TDW/PNR-style tiny-denominator fixtures).
# ======================================================================
print()
print("PART D2: revenue growth under 10% -> Not measurable - sales barely grew")

_tiny_growth_income = [{"Total Revenue": 1000.0}, {"Total Revenue": 1050.0}]  # +5%
_tiny_growth_balance = [
    {"Net PPE": 100.0, "Inventory": 10.0, "Accounts Receivable": 20.0, "Accounts Payable": 5.0},
    {"Net PPE": 300.0, "Inventory": 10.0, "Accounts Receivable": 20.0, "Accounts Payable": 5.0},
]
_tiny_growth_bundle = _bundle(_tiny_growth_income, _tiny_growth_balance, cols=["2020-12-31", "2024-12-31"])
_r = cee.check_capital_to_grow("MGX.AX", as_of_date=_AS_OF, bundle=_tiny_growth_bundle)
check("D2a: +5% revenue growth (under the 10% gate) -> Not measurable - sales barely grew",
      _r["band"] == cee.CAPITAL_NOT_MEASURABLE and _r["reason"] == "Not measurable - sales barely grew")
check("D2b: payback follows the main figure (cascades to Not measurable too)",
      _r["payback"]["band"] == cee.PAYBACK_NOT_MEASURABLE
      and "sales barely grew" in _r["payback"]["reason"])

_exactly_10pct_income = [{"Total Revenue": 1000.0}, {"Total Revenue": 1100.0}]  # exactly +10%
_exactly_10pct_bundle = _bundle(_exactly_10pct_income, _tiny_growth_balance, cols=["2020-12-31", "2024-12-31"])
_r = cee.check_capital_to_grow("T10PCT", as_of_date=_AS_OF, bundle=_exactly_10pct_bundle)
check("D2c: EXACTLY +10% growth (the gate's own boundary, half-open - "
      "measurable, not barely-grew)",
      _r["band"] != cee.CAPITAL_NOT_MEASURABLE)

_just_under_10pct_income = [{"Total Revenue": 1000.0}, {"Total Revenue": 1099.0}]  # +9.9%
_just_under_bundle = _bundle(_just_under_10pct_income, _tiny_growth_balance, cols=["2020-12-31", "2024-12-31"])
_r = cee.check_capital_to_grow("T99PCT", as_of_date=_AS_OF, bundle=_just_under_bundle)
check("D2d: +9.9% growth (just under the gate) -> Not measurable - sales barely grew",
      _r["band"] == cee.CAPITAL_NOT_MEASURABLE and _r["reason"] == "Not measurable - sales barely grew")

# A half whose own revenue barely grew shows "n/a" (None) while the
# OTHER half and the main figure (computed over the FULL window, which
# grew enough) still compute normally.
_half_cols = ["2020-12-31", "2022-12-31", "2024-12-31"]
_half_income = [{"Total Revenue": 100.0}, {"Total Revenue": 102.0}, {"Total Revenue": 200.0}]
_half_balance = [
    {"Net PPE": 10.0, "Inventory": 1.0, "Accounts Receivable": 2.0, "Accounts Payable": 1.0},
    {"Net PPE": 12.0, "Inventory": 1.0, "Accounts Receivable": 2.0, "Accounts Payable": 1.0},
    {"Net PPE": 30.0, "Inventory": 1.0, "Accounts Receivable": 2.0, "Accounts Payable": 1.0},
]
_half_bundle = _bundle(_half_income, _half_balance, cols=_half_cols)
_r = cee.check_capital_to_grow("THALF", as_of_date=_AS_OF, bundle=_half_bundle)
check("D2e: the main figure (100->200, +100%) is measurable",
      _r["band"] != cee.CAPITAL_NOT_MEASURABLE)
check("D2f: the FIRST half (100->102, +2%, under the gate) shows n/a (None)",
      _r["first_half_cents"] is None)
check("D2g: the SECOND half (102->200, +96%) still computes a real figure",
      _r["second_half_cents"] is not None)


# ======================================================================
# PART D3: negative incremental margin -> "Profit fell as sales rose"
# (XP/NCK.AX/VEI.OL/ATLC-style), display-mapping-only fix.
# ======================================================================
print()
print("PART D3: negative incremental margin -> Profit fell as sales rose (not Low)")


def _label(incr, avg, pass_=False, measurable=True, detail="x"):
    r = {"pass": pass_, "measurable": measurable,
         "incremental_operating_margin_pct": incr, "avg_operating_margin_pct": avg,
         "detail": detail}
    return cee._fixed_costs_label(r)


label, reason = _label(-13.0, 10.0)
check("D3a: incr=-13.0c (NCK.AX-style) -> 'Profit fell as sales rose', not Low",
      label == cee.FIXED_COSTS_PROFIT_FELL)
check("D3b: reason states the reduction in plain English with the c figure",
      "REDUCED profit" in reason and "13c" in reason)

label, reason = _label(-0.4, 10.0)
check("D3c: incr=-0.4c (ATLC-style, barely negative) -> still Profit fell, "
      "never rounds into Low",
      label == cee.FIXED_COSTS_PROFIT_FELL)

label, reason = _label(0.0, 10.0)
check("D3d: incr=0.0 EXACTLY (boundary) -> NOT Profit fell (0 is not < 0) - "
      "falls through to Low (0 < 15)",
      label == cee.FIXED_COSTS_LOW)

label, reason = _label(14.9, 10.0)
check("D3e: ordinary positive incr=14.9c (unaffected by this fix) -> still Low",
      label == cee.FIXED_COSTS_LOW)

label, reason = _label(30.0, 10.0, pass_=True)
check("D3f: a passing (High) case is completely unaffected", label == cee.FIXED_COSTS_HIGH)

# End-to-end through a real negative-incremental-margin income statement
# (profit fell as revenue rose across the window).
_cols5 = ["2020-12-31", "2021-12-31", "2022-12-31", "2023-12-31", "2024-12-31"]
_income_profit_fell = pd.DataFrame({
    _cols5[0]: {"Total Revenue": 100.0, "Operating Income": 20.0},
    _cols5[1]: {"Total Revenue": 110.0, "Operating Income": 18.0},
    _cols5[2]: {"Total Revenue": 120.0, "Operating Income": 15.0},
    _cols5[3]: {"Total Revenue": 130.0, "Operating Income": 12.0},
    _cols5[4]: {"Total Revenue": 150.0, "Operating Income": 5.0},
})
_bundle_profit_fell = {"income": _income_profit_fell, "balance": None, "cashflow": None,
                       "income_q": None, "cashflow_q": None}
_r = cee.check_fixed_costs("T_PROFITFELL", as_of_date=datetime.date(2026, 1, 1),
                            bundle=_bundle_profit_fell)
check("D3g: real income statement, revenue 100->150 (an upswing) but "
      "operating income 20->5 (fell) -> Profit fell as sales rose end-to-end",
      _r["label"] == cee.FIXED_COSTS_PROFIT_FELL)


# ======================================================================
# PART D4: insider totals - directors/officers only vs 10% holders
# (BLKB/SLDE/ACT-style).
# ======================================================================
print()
print("PART D4: insider totals exclude 10%-holder-only trades from the main figure")


def _dt(days_ago):
    return (datetime.datetime.now(datetime.timezone.utc)
            - datetime.timedelta(days=days_ago)).isoformat()


# A director's BUY (is_ten_percent_owner=False/0) and a 10%-holder-only
# SELL (is_ten_percent_owner=True/1) on the same ticker.
insider_store.add_filing("BLKB", "sec", "Form 4", filed_at=_dt(10), person="DirectorAlice",
                          action="BUY", quantity=1000, price=10.0, link="d4-l1",
                          is_ten_percent_owner=False)
insider_store.add_filing("BLKB", "sec", "Form 4", filed_at=_dt(5), person="BigFund",
                          action="SELL", quantity=5000, price=83.0, link="d4-l2",
                          is_ten_percent_owner=True)
_r = cee.check_insider_activity("BLKB", info={})
check("D4a: main direction is Buying (director only) - the 10%-holder SELL "
      "doesn't flip it to Mixed/Selling",
      _r["direction"] == "Buying" and _r["count"] == 1
      and abs(_r["total_value"] - 10000.0) < 0.01)
check("D4b: ten_percent_holder is a separate dict - Selling, the fund's own "
      "value ($415,000)",
      _r["ten_percent_holder"] is not None
      and _r["ten_percent_holder"]["direction"] == "Selling"
      and abs(_r["ten_percent_holder"]["total_value"] - (-415000.0)) < 0.01)

# A reporting owner who is BOTH a director AND a 10% holder counts in
# the MAIN figure (never excluded) - the Director's own "directors and
# officers only" wording means a 10%-holder-only exclusion, not "any
# 10% holder regardless of other roles".
insider_store.add_filing("DUALROLE", "sec", "Form 4", filed_at=_dt(3), person="DirectorWhoAlsoOwns10pct",
                          action="BUY", quantity=100, price=5.0, link="d4-l3",
                          is_ten_percent_owner=False)
_r = cee.check_insider_activity("DUALROLE", info={})
check("D4c: a director who is ALSO a 10% holder (is_ten_percent_owner=False, "
      "per the parser's own 'director/officer flag wins' rule) counts in the "
      "main figure, not excluded",
      _r["direction"] == "Buying" and _r["count"] == 1)

# A ticker with ONLY a 10%-holder trade (no director/officer activity at
# all) - the main figure reads "None", never drops the ticker.
insider_store.add_filing("SLDE", "sec", "Form 4", filed_at=_dt(2), person="PassiveIndexFund",
                          action="SELL", quantity=2000, price=81.0, link="d4-l4",
                          is_ten_percent_owner=True)
_r = cee.check_insider_activity("SLDE", info={})
check("D4d: a ticker with ONLY a 10%-holder trade reads 'None' in the main "
      "figure, never raises, never drops the ticker",
      _r["direction"] == "None" and _r["count"] == 0)
check("D4e: ...but ten_percent_holder still reports the fund's own activity",
      _r["ten_percent_holder"] is not None
      and _r["ten_percent_holder"]["direction"] == "Selling")

# ASX is unaffected - every 3Y filing is already a director disclosure,
# so ten_percent_holder is always None there regardless of the column.
insider_store.add_filing("ASXCO.AX", "asx", "3Y", filed_at=_dt(4), person="ASXDirector",
                          action="BUY", quantity=500, price=2.0, link="d4-l5")
_r = cee.check_insider_activity("ASXCO.AX")
check("D4f: ASX - ten_percent_holder is always None (3Y is already "
      "directors-only by definition)",
      _r["ten_percent_holder"] is None and _r["direction"] == "Buying")

# _parse_form4() itself: the reportingOwnerRelationship XML parsing.
_form4_xml_director = b"""<?xml version="1.0"?>
<ownershipDocument>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>Jane Director</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship><isDirector>1</isDirector><isOfficer>0</isOfficer>
    <isTenPercentOwner>0</isTenPercentOwner></reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable><nonDerivativeTransaction>
    <transactionAmounts><transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode></transactionAmounts>
    <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
    <transactionShares><value>100</value></transactionShares>
    <transactionPricePerShare><value>50</value></transactionPricePerShare>
  </nonDerivativeTransaction></nonDerivativeTable>
</ownershipDocument>"""

_form4_xml_ten_pct_only = b"""<?xml version="1.0"?>
<ownershipDocument>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>Big Fund LP</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship><isDirector>0</isDirector><isOfficer>0</isOfficer>
    <isTenPercentOwner>1</isTenPercentOwner></reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable><nonDerivativeTransaction>
    <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
    <transactionShares><value>200</value></transactionShares>
    <transactionPricePerShare><value>75</value></transactionPricePerShare>
  </nonDerivativeTransaction></nonDerivativeTable>
</ownershipDocument>"""

_form4_xml_no_relationship = b"""<?xml version="1.0"?>
<ownershipDocument>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>Old Style Filer</rptOwnerName></reportingOwnerId>
  </reportingOwner>
  <nonDerivativeTable><nonDerivativeTransaction>
    <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
    <transactionShares><value>10</value></transactionShares>
    <transactionPricePerShare><value>1</value></transactionPricePerShare>
  </nonDerivativeTransaction></nonDerivativeTable>
</ownershipDocument>"""


class _FakeResp:
    def __init__(self, content, status_code=200):
        self.content = content
        self.status_code = status_code
        self.headers = {}


import unittest.mock as mock

with mock.patch("insider_engine.requests.get", return_value=_FakeResp(_form4_xml_director)):
    parsed = insider_engine._parse_form4("https://example.com/form4.xml")
check("D4g: _parse_form4() reads isDirector=1 -> is_ten_percent_owner=False",
      parsed["is_ten_percent_owner"] is False and parsed["person"] == "Jane Director")

with mock.patch("insider_engine.requests.get", return_value=_FakeResp(_form4_xml_ten_pct_only)):
    parsed = insider_engine._parse_form4("https://example.com/form4.xml")
check("D4h: _parse_form4() reads isTenPercentOwner=1 with no director/officer "
      "flag -> is_ten_percent_owner=True",
      parsed["is_ten_percent_owner"] is True and parsed["person"] == "Big Fund LP")

with mock.patch("insider_engine.requests.get", return_value=_FakeResp(_form4_xml_no_relationship)):
    parsed = insider_engine._parse_form4("https://example.com/form4.xml")
check("D4i: a Form 4 with no reportingOwnerRelationship block at all -> "
      "is_ten_percent_owner stays None (unknown, never guessed False)",
      parsed["is_ten_percent_owner"] is None)


# ======================================================================
# PART D5: foreign private issuers (20-F filers) get no insider line.
# ======================================================================
print()
print("PART D5: US-listed foreign private issuers get no insider line (ABEV/BBVA/GSK/NVO/INFY-style)")

check("D5a: _is_foreign_private_issuer - USD listing / BRL statements (ABEV-style) -> True",
      cee._is_foreign_private_issuer("ABEV", {"currency": "USD", "financialCurrency": "BRL"}))
check("D5b: _is_foreign_private_issuer - USD listing / GBP statements (GSK-style) -> True",
      cee._is_foreign_private_issuer("GSK", {"currency": "USD", "financialCurrency": "GBP"}))
check("D5c: _is_foreign_private_issuer - USD/USD (a genuine US domestic filer) -> False",
      not cee._is_foreign_private_issuer("AAPL", {"currency": "USD", "financialCurrency": "USD"}))
check("D5d: _is_foreign_private_issuer - a ticker WITH a dot (already excluded by "
      "_market_for_ticker before this even runs) -> False regardless",
      not cee._is_foreign_private_issuer("CSL.AX", {"currency": "USD", "financialCurrency": "BRL"}))
check("D5e: _is_foreign_private_issuer - empty/missing info -> False, never guesses",
      not cee._is_foreign_private_issuer("ABEV", {}) and not cee._is_foreign_private_issuer("ABEV", None))

insider_store.add_filing("ABEV", "sec", "Form 4", filed_at=_dt(1), person="SomeoneFiledAnyway",
                          action="BUY", quantity=100, price=3.0, link="d5-l1", is_ten_percent_owner=False)
_r = cee.check_insider_activity("ABEV", info={"currency": "USD", "financialCurrency": "BRL"})
check("D5f: check_insider_activity() for a foreign private issuer returns None "
      "(no line at all), even though a filing happens to exist in the store",
      _r is None)

_r = cee.check_insider_activity("AAPL", info={"currency": "USD", "financialCurrency": "USD"})
check("D5g: a genuine US domestic filer (USD/USD) still gets a real insider "
      "check, unaffected by D5", _r is not None)

check("D5h: check_company() passes `bundle` through to check_insider_activity() "
      "so a caller that already fetched a bundle never triggers a second fetch "
      "(source-inspection check)",
      "insider = check_insider_activity(ticker, market=market, bundle=bundle)"
      in __import__("inspect").getsource(cee.check_company))


print(f"\nTASK 127 PART D CARD EXTRAS FIXES RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
