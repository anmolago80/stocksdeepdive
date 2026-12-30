"""
TASK 123B Stage 1 (Director-directed, owner-approved spec, 28 Dec
2026 - REPLACES all earlier same-day text) - "Capital to grow" +
"Payback" lines (Buffett's See's Candy test). CHECK ONLY - added to
the existing card_extras_engine.py + the existing owner-only "Card
extras check" admin panel. Zero edits to any existing card, scoring,
scheduler, or Deep Dive code.

Part A - Capital to grow: net tangible operating assets (NTA) = net
PP&E + inventory + accounts receivable - accounts payable. Main
figure = (NTA latest - NTA earliest) / (revenue latest - revenue
earliest) over the last 5 fiscal years on file (earliest/latest must
be >=3 years apart). Bands: Very low <15c | Low 15-50c | Medium 50c-
$1.00 | High >$1.00. Half figures (earliest->middle, middle->latest)
drive the "getting heavier/lighter" trend note. Not measurable: banks/
insurers (financials_classifier, same as moat_engine), revenue flat/
down, fewer than 3 years apart, or any of the 4 balance-sheet items
missing.

Part B - Payback (new): payback years = (NTA latest - NTA earliest) /
(operating profit latest - operating profit earliest), using the SAME
earliest/latest FY as Part A - never check_operating_leverage()'s own
low/high-REVENUE year selection, which can differ; that function
stays unchanged. Bands: Very fast <1yr | Fast 1-3 | Moderate 3-5 |
Slow 5-10 | Poor >10. Operating profit fell/flat while sales rose:
"Not paying back". NTA fell while profit rose: "Very fast - growth
released capital". Not measurable whenever Part A isn't, or operating
profit is missing.

Run: python3 tests/test_director_task123b_capital_to_grow_stage1.py
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd

import card_extras_engine as cee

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


print("PART A: See's fixture - sales 30->383, NTA 8->40 -> ~9c, Very low")

_sees_income = [{"Total Revenue": 30.0}, {"Total Revenue": 383.0}]
# NTA = net_ppe + inventory + AR - AP. Earliest: 2+1+1-0=4... keep it
# simple with net_ppe carrying the whole NTA figure and the other 3
# rows flat/zero, so NTA_earliest=8, NTA_latest=40 exactly as given.
_sees_balance = [
    {"Net PPE": 8.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 40.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
]
_sees_bundle = _bundle(_sees_income, _sees_balance, cols=["2020-12-31", "2024-12-31"])
_r = cee.check_capital_to_grow("SEES", as_of_date=_AS_OF, bundle=_sees_bundle)
check("A1: See's fixture -> main_cents ~9.1 (32/353*100)",
      _r["band"] != cee.CAPITAL_NOT_MEASURABLE and abs(_r["main_cents"] - 9.1) < 0.2)
check("A2: See's fixture -> band Very low", _r["band"] == cee.CAPITAL_VERY_LOW)
check("A3: See's fixture -> reason carries the See's note and the ~9c figure",
      "See's ~10c" in _r["reason"] and "9c" in _r["reason"])


print()
print("PART B: railroad-type fixture (heavy capital, little revenue growth) -> High")

_rr_income = [{"Total Revenue": 500.0}, {"Total Revenue": 600.0}]
_rr_balance = [
    {"Net PPE": 1000.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 1500.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
]
_rr_bundle = _bundle(_rr_income, _rr_balance, cols=["2020-12-31", "2024-12-31"])
_r = cee.check_capital_to_grow("RAIL", as_of_date=_AS_OF, bundle=_rr_bundle)
check("B1: railroad-type fixture -> main_cents 500.0 (500/100*100)",
      abs(_r["main_cents"] - 500.0) < 0.01)
check("B2: railroad-type fixture -> band High", _r["band"] == cee.CAPITAL_HIGH)


print()
print("PART C: band boundaries - 14.9c/15c/50c/$1.00")


def _ratio_fixture(cents_target):
    # NTA delta chosen so (NTA_latest - NTA_earliest) / 100 == cents_target
    # cents, with revenue delta fixed at 100 (earliest 100 -> latest 200).
    delta = cents_target
    income = [{"Total Revenue": 100.0}, {"Total Revenue": 200.0}]
    balance = [
        {"Net PPE": 50.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
         "Goodwill And Other Intangible Assets": 0.0},
        {"Net PPE": 50.0 + delta, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
         "Goodwill And Other Intangible Assets": 0.0},
    ]
    return _bundle(income, balance, cols=["2020-12-31", "2024-12-31"])


for cents, expected_band, label in [
    (14.9, cee.CAPITAL_VERY_LOW, "C1: 14.9c -> Very low"),
    (15.0, cee.CAPITAL_LOW, "C2: exactly 15c -> Low"),
    (50.0, cee.CAPITAL_MEDIUM, "C3: exactly 50c -> Medium"),
    (100.0, cee.CAPITAL_HIGH, "C4: exactly $1.00 (100c) -> High"),
]:
    _r = cee.check_capital_to_grow("BND", as_of_date=_AS_OF, bundle=_ratio_fixture(cents))
    check(label, _r["band"] == expected_band)


print()
print("PART D: middle-year pick for 4 and 5 years")

_cols5 = ["2020-12-31", "2021-12-31", "2022-12-31", "2023-12-31", "2024-12-31"]
_income5 = [{"Total Revenue": v} for v in (100.0, 150.0, 200.0, 250.0, 300.0)]
_balance5 = [
    {"Net PPE": v, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0}
    for v in (10.0, 20.0, 30.0, 40.0, 50.0)
]
_r5 = cee.check_capital_to_grow("MID5", as_of_date=_AS_OF, bundle=_bundle(_income5, _balance5, cols=_cols5))
# 5 years: middle index = 5//2 = 2 -> 2022-12-31 (FY3 of 5).
# first half: (30-10)/(200-100)*100 = 20c; second half: (50-30)/(300-200)*100 = 20c.
check("D1: 5 years -> first/second half both computed (middle = FY3)",
      _r5["first_half_cents"] is not None and _r5["second_half_cents"] is not None)
check("D2: 5 years -> first half ~20c, second half ~20c (same band -> no trend)",
      abs(_r5["first_half_cents"] - 20.0) < 0.01 and abs(_r5["second_half_cents"] - 20.0) < 0.01
      and _r5["trend"] is None)

_cols4 = ["2021-12-31", "2022-12-31", "2023-12-31", "2024-12-31"]
_income4 = [{"Total Revenue": v} for v in (100.0, 150.0, 200.0, 250.0)]
_balance4 = [
    {"Net PPE": v, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0}
    for v in (10.0, 20.0, 40.0, 50.0)
]
_r4 = cee.check_capital_to_grow("MID4", as_of_date=_AS_OF, bundle=_bundle(_income4, _balance4, cols=_cols4))
# 4 years (FY1..FY4): middle index = 4//2 = 2 -> FY3 (2023-12-31), per the
# Director's own "tie use the later one, e.g. FY1..FY4 -> FY3" example.
# first half: (40-10)/(200-100)*100 = 30c; second half: (50-40)/(250-200)*100 = 20c.
check("D3: 4 years -> middle picked at FY3 (ties break later)",
      abs(_r4["first_half_cents"] - 30.0) < 0.01 and abs(_r4["second_half_cents"] - 20.0) < 0.01)


print()
print("PART E: getting heavier / getting lighter trend")

_heavier_balance = [
    {"Net PPE": 10.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 15.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},   # +5 / +50 rev = 10c (Very low)
    {"Net PPE": 95.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},   # +80 / +50 rev = 160c (High)
]
_heavier_income = [{"Total Revenue": v} for v in (100.0, 150.0, 200.0)]
_r = cee.check_capital_to_grow(
    "HEAVIER", as_of_date=_AS_OF,
    bundle=_bundle(_heavier_income, _heavier_balance, cols=["2020-12-31", "2022-12-31", "2024-12-31"]))
check("E1: first half Very low, second half High -> 'getting heavier'", _r["trend"] == "getting heavier")

_lighter_balance = [
    {"Net PPE": 10.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 90.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},   # +80 / +50 rev = 160c (High)
    {"Net PPE": 95.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},   # +5 / +50 rev = 10c (Very low)
]
_lighter_income = [{"Total Revenue": v} for v in (100.0, 150.0, 200.0)]
_r = cee.check_capital_to_grow(
    "LIGHTER", as_of_date=_AS_OF,
    bundle=_bundle(_lighter_income, _lighter_balance, cols=["2020-12-31", "2022-12-31", "2024-12-31"]))
check("E2: first half High, second half Very low -> 'getting lighter'", _r["trend"] == "getting lighter")


print()
print("PART F: one half with falling revenue -> n/a for that half")

_fallinghalf_income = [{"Total Revenue": v} for v in (200.0, 150.0, 300.0)]
_fallinghalf_balance = [
    {"Net PPE": 10.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 20.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 40.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
]
_r = cee.check_capital_to_grow(
    "FALLHALF", as_of_date=_AS_OF,
    bundle=_bundle(_fallinghalf_income, _fallinghalf_balance, cols=["2020-12-31", "2022-12-31", "2024-12-31"]))
check("F1: first half's revenue fell -> first_half_cents is None (n/a)", _r["first_half_cents"] is None)
check("F2: second half still computed", _r["second_half_cents"] is not None)
check("F3: main figure still shown (overall revenue rose 200->300)", _r["band"] is not None)
check("F4: no trend note when either half is n/a", _r["trend"] is None)


print()
print("PART G: NTA fell while sales rose -> 'Very low - growth released capital'")

_released_income = [{"Total Revenue": v} for v in (100.0, 300.0)]
_released_balance = [
    {"Net PPE": 80.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 72.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},   # NTA fell 80->72, revenue rose
]
_r = cee.check_capital_to_grow(
    "RELEASED", as_of_date=_AS_OF,
    bundle=_bundle(_released_income, _released_balance, cols=["2020-12-31", "2024-12-31"]))
check("G1: NTA fell while sales rose -> band Very low", _r["band"] == cee.CAPITAL_VERY_LOW)
check("G2: reason says 'growth released capital' with the actual (negative) figure",
      "growth released capital" in _r["reason"] and "-4c" in _r["reason"])


print()
print("PART H: revenue fell overall -> Not measurable")

_revfell_income = [{"Total Revenue": v} for v in (300.0, 100.0)]
_revfell_balance = [
    {"Net PPE": 10.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 20.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
]
_r = cee.check_capital_to_grow(
    "REVFELL", as_of_date=_AS_OF,
    bundle=_bundle(_revfell_income, _revfell_balance, cols=["2020-12-31", "2024-12-31"]))
check("H1: revenue fell overall -> Not measurable", _r["band"] == cee.CAPITAL_NOT_MEASURABLE)
check("H2: reason says sales barely grew (TASK 127 PART D2 - supersedes the old "
      "'revenue flat or down' wording, which this exact flat-revenue fixture now "
      "falls under as a subset: growth under 10% of the starting year)",
      "sales barely grew" in _r["reason"])


print()
print("PART I: bank/insurer -> Not measurable (financials_classifier, same as moat_engine)")

_bank_bundle = _bundle(_sees_income, _sees_balance, info={"sector": "Financial Services"},
                        cols=["2020-12-31", "2024-12-31"])
_r = cee.check_capital_to_grow("BANK", as_of_date=_AS_OF, bundle=_bank_bundle)
check("I1: Financial Services sector -> Not measurable", _r["band"] == cee.CAPITAL_NOT_MEASURABLE)
check("I2: reason names the bank/insurer gate", "bank/insurer" in _r["reason"])


print()
print("PART J: missing payables (and other individual missing items) -> says which one")

_missing_ap_balance = [
    {"Net PPE": 8.0, "Inventory": 1.0, "Accounts Receivable": 1.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 40.0, "Inventory": 1.0, "Accounts Receivable": 1.0,
     "Goodwill And Other Intangible Assets": 0.0},
]
_r = cee.check_capital_to_grow(
    "NOAP", as_of_date=_AS_OF,
    bundle=_bundle(_sees_income, _missing_ap_balance, cols=["2020-12-31", "2024-12-31"]))
check("J1: missing accounts payable row entirely -> Not measurable, names it",
      _r["band"] == cee.CAPITAL_NOT_MEASURABLE and "accounts payable" in _r["reason"])

_missing_ppe_balance = [
    {"Inventory": 1.0, "Accounts Receivable": 1.0, "Accounts Payable": 1.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Inventory": 1.0, "Accounts Receivable": 1.0, "Accounts Payable": 1.0,
     "Goodwill And Other Intangible Assets": 0.0},
]
_r = cee.check_capital_to_grow(
    "NOPPE", as_of_date=_AS_OF,
    bundle=_bundle(_sees_income, _missing_ppe_balance, cols=["2020-12-31", "2024-12-31"]))
check("J2: missing net PP&E row entirely -> Not measurable, names it",
      _r["band"] == cee.CAPITAL_NOT_MEASURABLE and "net PP&E" in _r["reason"])


print()
print("PART K: acquisitions flag - goodwill+intangibles growth > 20% of revenue increase")

_acq_income = [{"Total Revenue": v} for v in (100.0, 200.0)]
_acq_balance = [
    {"Net PPE": 10.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 5.0},
    {"Net PPE": 20.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 30.0},   # +25 goodwill vs +100 revenue = 25% > 20%
]
_r = cee.check_capital_to_grow(
    "ACQ", as_of_date=_AS_OF,
    bundle=_bundle(_acq_income, _acq_balance, cols=["2020-12-31", "2024-12-31"]))
check("K1: goodwill+intangibles grew >20% of the revenue increase -> acquisitions flag set",
      _r["acquisitions"] is True)

_noacq_balance = [
    {"Net PPE": 10.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 5.0},
    {"Net PPE": 20.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 10.0},   # +5 goodwill vs +100 revenue = 5% < 20%
]
_r = cee.check_capital_to_grow(
    "NOACQ", as_of_date=_AS_OF,
    bundle=_bundle(_acq_income, _noacq_balance, cols=["2020-12-31", "2024-12-31"]))
check("K2: goodwill+intangibles growth below the 20% threshold -> no acquisitions flag",
      _r["acquisitions"] is False)


print()
print("PART L: fewer than 3 years apart -> Not measurable")

_tooclose_income = [{"Total Revenue": v} for v in (100.0, 150.0)]
_tooclose_balance = [
    {"Net PPE": 10.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 20.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
]
_r = cee.check_capital_to_grow(
    "TOOCLOSE", as_of_date=_AS_OF,
    bundle=_bundle(_tooclose_income, _tooclose_balance, cols=["2022-12-31", "2024-12-31"]))
check("L1: earliest/latest only 2 years apart -> Not measurable", _r["band"] == cee.CAPITAL_NOT_MEASURABLE)
check("L2: reason says fewer than 3 years apart", "fewer than 3 years apart" in _r["reason"])


print()
print("PART M: missing statements / bad bundle -> Not measurable, never raises")

_r = cee.check_capital_to_grow(
    "NOBAL", as_of_date=_AS_OF,
    bundle={"income": None, "balance": None, "cashflow": None, "income_q": None,
            "cashflow_q": None, "info": {}})
check("M1: missing balance sheet entirely -> Not measurable, no crash", _r["band"] == cee.CAPITAL_NOT_MEASURABLE)

_r = cee.check_capital_to_grow("NOBUNDLE", as_of_date=_AS_OF, bundle=42)
check("M2: a bundle that can't be processed at all -> Not measurable, never raises out",
      _r["band"] == cee.CAPITAL_NOT_MEASURABLE)


print()
print("PART N: check_company()/run_full_check() wiring (no change to insider/fixed costs)")

_combined = cee.check_company("SEES", market=None, as_of_date=_AS_OF, bundle=_sees_bundle)
check("N1: check_company() includes a capital_to_grow key",
      "capital_to_grow" in _combined and _combined["capital_to_grow"]["band"] == cee.CAPITAL_VERY_LOW)
check("N2: check_company() still returns insider/fixed_costs/error unchanged in shape",
      set(_combined.keys()) == {"ticker", "insider", "fixed_costs", "capital_to_grow", "error"})
check("N3: check_capital_to_grow()'s own 'payback' sub-dict is always present",
      "payback" in _combined["capital_to_grow"])


print()
print("PART O: bakery fixture - sales 100->150, profit 10->25, NTA 40->60 "
      "-> capital 40c Low, payback 1.3 Fast")

_bakery_income = [{"Total Revenue": 100.0, "Operating Income": 10.0},
                   {"Total Revenue": 150.0, "Operating Income": 25.0}]
_bakery_balance = [
    {"Net PPE": 40.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 60.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
]
_bakery_bundle = _bundle(_bakery_income, _bakery_balance, cols=["2020-12-31", "2024-12-31"])
_r = cee.check_capital_to_grow("BAKERY", as_of_date=_AS_OF, bundle=_bakery_bundle)
check("O1: bakery -> capital band Low, ~40c", _r["band"] == cee.CAPITAL_LOW and abs(_r["main_cents"] - 40.0) < 0.1)
check("O2: bakery -> payback ~1.3 years, band Fast",
      _r["payback"]["band"] == cee.PAYBACK_FAST and abs(_r["payback"]["years"] - 1.3) < 0.05)
check("O3: bakery -> payback reason carries the years figure",
      "1.3 years" in _r["payback"]["reason"])


print()
print("PART P: payback band boundaries - 0.99/1/3/5/10 years")


def _payback_ratio_fixture(years_target):
    # NTA delta chosen so (NTA_latest - NTA_earliest) / 10 == years_target,
    # with operating profit delta fixed at 10 (earliest 10 -> latest 20).
    delta = years_target * 10.0
    income = [{"Total Revenue": 100.0, "Operating Income": 10.0},
              {"Total Revenue": 200.0, "Operating Income": 20.0}]
    balance = [
        {"Net PPE": 50.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
         "Goodwill And Other Intangible Assets": 0.0},
        {"Net PPE": 50.0 + delta, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
         "Goodwill And Other Intangible Assets": 0.0},
    ]
    return _bundle(income, balance, cols=["2020-12-31", "2024-12-31"])


for years, expected_band, label in [
    (0.99, cee.PAYBACK_VERY_FAST, "P1: 0.99yr -> Very fast"),
    (1.0, cee.PAYBACK_FAST, "P2: exactly 1yr -> Fast"),
    (3.0, cee.PAYBACK_MODERATE, "P3: exactly 3yr -> Moderate"),
    (5.0, cee.PAYBACK_SLOW, "P4: exactly 5yr -> Slow"),
    (10.0, cee.PAYBACK_POOR, "P5: exactly 10yr -> Poor"),
]:
    _r = cee.check_capital_to_grow("PBBND", as_of_date=_AS_OF, bundle=_payback_ratio_fixture(years))
    check(label, _r["payback"]["band"] == expected_band)


print()
print("PART Q: operating profit fell/flat while sales rose -> 'Not paying back'")

_notpaying_income = [{"Total Revenue": 100.0, "Operating Income": 20.0},
                      {"Total Revenue": 200.0, "Operating Income": 15.0}]
_notpaying_balance = [
    {"Net PPE": 10.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 30.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
]
_r = cee.check_capital_to_grow(
    "NOTPAY", as_of_date=_AS_OF,
    bundle=_bundle(_notpaying_income, _notpaying_balance, cols=["2020-12-31", "2024-12-31"]))
check("Q1: operating profit fell while sales rose -> payback 'Not paying back'",
      _r["payback"]["band"] == cee.PAYBACK_NOT_PAYING_BACK and _r["payback"]["reason"] == "Not paying back")
check("Q2: capital's own main figure is UNAFFECTED by payback's own gate "
      "(still a normal measurable band)", _r["band"] != cee.CAPITAL_NOT_MEASURABLE)

_flat_income = [{"Total Revenue": 100.0, "Operating Income": 20.0},
                 {"Total Revenue": 200.0, "Operating Income": 20.0}]
_r = cee.check_capital_to_grow(
    "FLATPROFIT", as_of_date=_AS_OF,
    bundle=_bundle(_flat_income, _notpaying_balance, cols=["2020-12-31", "2024-12-31"]))
check("Q3: operating profit exactly FLAT while sales rose -> also 'Not paying back'",
      _r["payback"]["band"] == cee.PAYBACK_NOT_PAYING_BACK)


print()
print("PART R: NTA fell while profit rose -> payback 'Very fast - growth released capital'")

_pbreleased_income = [{"Total Revenue": 100.0, "Operating Income": 10.0},
                       {"Total Revenue": 300.0, "Operating Income": 30.0}]
_pbreleased_balance = [
    {"Net PPE": 80.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 72.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},   # NTA fell 80->72, profit rose 10->30
]
_r = cee.check_capital_to_grow(
    "PBRELEASED", as_of_date=_AS_OF,
    bundle=_bundle(_pbreleased_income, _pbreleased_balance, cols=["2020-12-31", "2024-12-31"]))
check("R1: NTA fell while profit rose -> payback band Very fast",
      _r["payback"]["band"] == cee.PAYBACK_VERY_FAST)
check("R2: payback reason says 'growth released capital' (no figure, per spec's literal wording)",
      _r["payback"]["reason"] == "Very fast - growth released capital")
check("R3: capital's OWN case is the SAME NTA-fell-while-sales-rose special "
      "case too (both A and B read the same NTA delta)", _r["band"] == cee.CAPITAL_VERY_LOW)


print()
print("PART S: missing operating profit -> payback Not measurable, capital unaffected")

_noop_income = [{"Total Revenue": 100.0}, {"Total Revenue": 300.0}]  # no Operating Income row at all
_r = cee.check_capital_to_grow(
    "NOOP", as_of_date=_AS_OF,
    bundle=_bundle(_noop_income, _sees_balance, cols=["2020-12-31", "2024-12-31"]))
check("S1: no Operating Income row at all -> payback Not measurable",
      _r["payback"]["band"] == cee.PAYBACK_NOT_MEASURABLE
      and "operating profit" in _r["payback"]["reason"])
check("S2: capital's own main figure is still computed normally", _r["band"] != cee.CAPITAL_NOT_MEASURABLE)

_cols3 = ["2020-12-31", "2022-12-31", "2024-12-31"]
_partialop_income = [{"Total Revenue": 100.0, "Operating Income": 10.0},
                      {"Total Revenue": 200.0},  # middle year missing Operating Income - irrelevant to A/B
                      {"Total Revenue": 300.0}]  # LATEST year missing Operating Income - blocks payback
_partialop_balance = [
    {"Net PPE": 10.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 20.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 30.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
]
_r = cee.check_capital_to_grow(
    "PARTIALOP", as_of_date=_AS_OF,
    bundle=_bundle(_partialop_income, _partialop_balance, cols=_cols3))
check("S3: operating profit missing specifically at the LATEST fiscal year "
      "(present at earliest, irrelevant-missing at middle) -> payback Not measurable",
      _r["payback"]["band"] == cee.PAYBACK_NOT_MEASURABLE)
check("S4: capital's own main figure still computed (uses earliest/latest NTA only)",
      _r["band"] != cee.CAPITAL_NOT_MEASURABLE)


print()
print("PART T: payback uses the SAME earliest/latest FY as capital - never "
      "check_operating_leverage()'s own low/high-REVENUE year selection, "
      "which can legitimately differ")

import cyclical_gems_engine

# Revenue dips in the middle (not monotonic), so check_operating_leverage()'s
# own low/high-revenue-year picks (lowest revenue = 2022, highest = 2024)
# differ from capital's own CHRONOLOGICAL earliest (2020) and latest (2024).
_nonmono_income = [{"Total Revenue": 150.0, "Operating Income": 15.0},
                    {"Total Revenue": 100.0, "Operating Income": 10.0},
                    {"Total Revenue": 300.0, "Operating Income": 40.0}]
_nonmono_balance = [
    {"Net PPE": 20.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 10.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 60.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
]
_nonmono_bundle = _bundle(_nonmono_income, _nonmono_balance, cols=_cols3)
_r = cee.check_capital_to_grow("NONMONO", as_of_date=_AS_OF, bundle=_nonmono_bundle)
# chronological earliest=2020(NTA=20,op=15), latest=2024(NTA=60,op=40):
# payback years = (60-20)/(40-15) = 40/25 = 1.6 -> Fast.
check("T1: payback computed from the CHRONOLOGICAL earliest/latest FY "
      "(2020->2024), not the low/high-revenue years (2022 low, 2024 high) "
      "check_operating_leverage() would have picked",
      abs(_r["payback"]["years"] - 1.6) < 0.05)

_as_of_bundle_t = cyclical_gems_engine._as_of_bundle(_nonmono_bundle, _AS_OF)
_oi_result = cyclical_gems_engine.check_operating_leverage(_as_of_bundle_t)
check("T2: sanity check - check_operating_leverage()'s OWN low/high-revenue "
      "year selection genuinely differs from capital's chronological "
      "earliest/latest here (proves T1 isn't a coincidence)",
      _oi_result["measurable"] and
      (_oi_result["low_revenue_year"] != "2020-12-31" or _oi_result["high_revenue_year"] != "2024-12-31"))


print()
print("PART U: construction in progress (CIP) excluded from NTA")

_cip_income = [{"Total Revenue": 100.0, "Operating Income": 10.0},
               {"Total Revenue": 200.0, "Operating Income": 20.0}]
_cip_balance_with_cip = [
    {"Net PPE": 20.0, "Construction In Progress": 0.0, "Inventory": 0.0,
     "Accounts Receivable": 0.0, "Accounts Payable": 0.0, "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 120.0, "Construction In Progress": 100.0, "Inventory": 0.0,
     "Accounts Receivable": 0.0, "Accounts Payable": 0.0, "Goodwill And Other Intangible Assets": 0.0},
]
_r = cee.check_capital_to_grow(
    "CIPTEST", as_of_date=_AS_OF,
    bundle=_bundle(_cip_income, _cip_balance_with_cip, cols=["2020-12-31", "2024-12-31"]))
check("U1: with CIP excluded, NTA barely grew (20->20 after subtracting "
      "CIP) despite Net PPE growing 20->120 -> band Very low, not High",
      _r["band"] == cee.CAPITAL_VERY_LOW and abs(_r["main_cents"]) < 1.0)

_cip_balance_no_cip_row = [
    {"Net PPE": 20.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 120.0, "Inventory": 0.0, "Accounts Receivable": 0.0, "Accounts Payable": 0.0,
     "Goodwill And Other Intangible Assets": 0.0},
]
_r_nocip = cee.check_capital_to_grow(
    "NOCIPROW", as_of_date=_AS_OF,
    bundle=_bundle(_cip_income, _cip_balance_no_cip_row, cols=["2020-12-31", "2024-12-31"]))
check("U2: CIP row missing entirely -> treated as 0, NOT a not-measurable "
      "reason (capital still computed, full NTA growth counted)",
      _r_nocip["band"] == cee.CAPITAL_HIGH and not _r_nocip["cip_reported"])
check("U3: cip_reported is True when the CIP row IS present at the "
      "latest FY (even at value 0.0)", _r["cip_reported"] is True)


print()
print("PART V: capex/depreciation boundary - 1.99 off, 2.0 on, BOTH "
      "of the latest 2 fiscal years required")


def _growth_capex_fixture(ratio_year1, ratio_year2, cip_latest=0.0):
    income = [{"Total Revenue": 100.0, "Operating Income": 10.0},
              {"Total Revenue": 200.0, "Operating Income": 20.0}]
    balance = [
        {"Net PPE": 100.0, "Construction In Progress": 0.0, "Inventory": 0.0,
         "Accounts Receivable": 0.0, "Accounts Payable": 0.0, "Goodwill And Other Intangible Assets": 0.0},
        {"Net PPE": 110.0, "Construction In Progress": cip_latest, "Inventory": 0.0,
         "Accounts Receivable": 0.0, "Accounts Payable": 0.0, "Goodwill And Other Intangible Assets": 0.0},
    ]
    cashflow = [
        {"Capital Expenditure": -(ratio_year1 * 10.0), "Depreciation And Amortization": 10.0},
        {"Capital Expenditure": -(ratio_year2 * 10.0), "Depreciation And Amortization": 10.0},
    ]
    return _bundle(income, balance, cols=["2020-12-31", "2024-12-31"], cashflow_rows=cashflow)


_r = cee.check_capital_to_grow("CAPEX199", as_of_date=_AS_OF, bundle=_growth_capex_fixture(1.99, 1.99))
check("V1: 1.99x in both years -> capex route does NOT fire", _r["growth"]["flag"] is False)

_r = cee.check_capital_to_grow("CAPEX200", as_of_date=_AS_OF, bundle=_growth_capex_fixture(2.0, 2.0))
check("V2: exactly 2.0x in both years -> capex route fires",
      _r["growth"]["flag"] is True and "capex 2.0x depreciation" in _r["growth"]["evidence"])

_r = cee.check_capital_to_grow("CAPEXMIXED", as_of_date=_AS_OF, bundle=_growth_capex_fixture(2.0, 1.99))
check("V3: one year at 2.0, the OTHER at 1.99 -> does NOT fire (both of "
      "the latest 2 years are required, not just one)", _r["growth"]["flag"] is False)


print()
print("PART W: construction-in-progress 10% boundary")


def _cip_pct_fixture(cip_latest, net_ppe_latest):
    # Realistic millions-scale dollar values, so the evidence text's own
    # "$Xm being built" formatting is meaningful (unlike Part V's small
    # ratio-only numbers, which never produce a dollar string).
    income = [{"Total Revenue": 100.0, "Operating Income": 10.0},
              {"Total Revenue": 200.0, "Operating Income": 20.0}]
    balance = [
        {"Net PPE": 100_000_000.0, "Construction In Progress": 0.0, "Inventory": 0.0,
         "Accounts Receivable": 0.0, "Accounts Payable": 0.0, "Goodwill And Other Intangible Assets": 0.0},
        {"Net PPE": net_ppe_latest, "Construction In Progress": cip_latest, "Inventory": 0.0,
         "Accounts Receivable": 0.0, "Accounts Payable": 0.0, "Goodwill And Other Intangible Assets": 0.0},
    ]
    return _bundle(income, balance, cols=["2020-12-31", "2024-12-31"])


_r = cee.check_capital_to_grow("CIPOVER10", as_of_date=_AS_OF,
                                bundle=_cip_pct_fixture(cip_latest=120_000_000.0, net_ppe_latest=1_000_000_000.0))
check("W1: CIP 12% of net PP&E (>10%) -> CIP route fires",
      _r["growth"]["flag"] is True and "being built" in _r["growth"]["evidence"])
check("W1b: evidence shows the dollar figure in millions ($120m)", "$120m" in _r["growth"]["evidence"])

_r_at_10pct = cee.check_capital_to_grow(
    "CIPEXACT10", as_of_date=_AS_OF,
    bundle=_cip_pct_fixture(cip_latest=100_000_000.0, net_ppe_latest=1_000_000_000.0))
check("W2: exactly 10% (not strictly greater than 10%) -> CIP route does NOT fire",
      _r_at_10pct["growth"]["flag"] is False)


print()
print("PART X: growth flag ON + payback Slow/Poor/Not paying back -> "
      "'Too early - investment not yet producing' (years figure kept)")

_slow_income = [{"Total Revenue": 100.0, "Operating Income": 10.0},
                 {"Total Revenue": 200.0, "Operating Income": 20.0}]
_slow_balance = [
    {"Net PPE": 10.0, "Construction In Progress": 0.0, "Inventory": 0.0,
     "Accounts Receivable": 0.0, "Accounts Payable": 0.0, "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 170.0, "Construction In Progress": 20.0, "Inventory": 0.0,
     "Accounts Receivable": 0.0, "Accounts Payable": 0.0, "Goodwill And Other Intangible Assets": 0.0},
]
# NTA earliest=10, NTA latest=170-20=150 -> delta=140; profit delta=10
# -> payback years = 140/10 = 14 -> Poor on its own; here chosen as a
# Slow-range example instead: dial NTA delta down.
_slow_balance2 = [
    {"Net PPE": 10.0, "Construction In Progress": 0.0, "Inventory": 0.0,
     "Accounts Receivable": 0.0, "Accounts Payable": 0.0, "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 90.0, "Construction In Progress": 20.0, "Inventory": 0.0,
     "Accounts Receivable": 0.0, "Accounts Payable": 0.0, "Goodwill And Other Intangible Assets": 0.0},
]
# NTA earliest=10, NTA latest=90-20=70 -> delta=60; profit delta=10
# -> payback years = 60/10 = 6 -> Slow (5-10). CIP=20 is >10% of 90
# net PP&E -> growth flag fires via the CIP route.
_r = cee.check_capital_to_grow(
    "SLOWFLAG", as_of_date=_AS_OF, bundle=_bundle(_slow_income, _slow_balance2, cols=["2020-12-31", "2024-12-31"]))
check("X1: growth flag is ON (CIP route) for this fixture", _r["growth"]["flag"] is True)
check("X2: raw payback would be Slow (~6yr), but flag ON overrides band to 'Too early'",
      _r["payback"]["band"] == cee.PAYBACK_TOO_EARLY)
check("X3: reason is the exact literal override text",
      _r["payback"]["reason"] == "Too early - investment not yet producing")
check("X4: the raw years figure (~6.0) is STILL kept, not blanked out",
      _r["payback"]["years"] is not None and abs(_r["payback"]["years"] - 6.0) < 0.1)


print()
print("PART Y: growth flag ON + payback Very fast/Fast/Moderate -> band "
      "kept, reason gets ' - more investment underway'")

_fast_balance = [
    {"Net PPE": 10.0, "Construction In Progress": 0.0, "Inventory": 0.0,
     "Accounts Receivable": 0.0, "Accounts Payable": 0.0, "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 35.0, "Construction In Progress": 20.0, "Inventory": 0.0,
     "Accounts Receivable": 0.0, "Accounts Payable": 0.0, "Goodwill And Other Intangible Assets": 0.0},
]
# NTA earliest=10, NTA latest=35-20=15 -> delta=5; profit delta=10 ->
# payback years = 5/10 = 0.5 -> Very fast on its own (not a useful
# "band kept" demo since Very fast has no trailing "~X years" text to
# distinguish easily) - use a Fast-range example instead by scaling NTA.
_fast_balance2 = [
    {"Net PPE": 10.0, "Construction In Progress": 0.0, "Inventory": 0.0,
     "Accounts Receivable": 0.0, "Accounts Payable": 0.0, "Goodwill And Other Intangible Assets": 0.0},
    {"Net PPE": 45.0, "Construction In Progress": 20.0, "Inventory": 0.0,
     "Accounts Receivable": 0.0, "Accounts Payable": 0.0, "Goodwill And Other Intangible Assets": 0.0},
]
# NTA earliest=10, NTA latest=45-20=25 -> delta=15; profit delta=10 ->
# payback years = 15/10 = 1.5 -> Fast (1-3). CIP=20 is >10% of 45 net
# PP&E -> growth flag fires.
_r = cee.check_capital_to_grow(
    "FASTFLAG", as_of_date=_AS_OF, bundle=_bundle(_slow_income, _fast_balance2, cols=["2020-12-31", "2024-12-31"]))
check("Y1: growth flag is ON (CIP route) for this fixture", _r["growth"]["flag"] is True)
check("Y2: raw payback band Fast is KEPT (not overridden to Too early)",
      _r["payback"]["band"] == cee.PAYBACK_FAST)
check("Y3: reason carries BOTH the original years text AND the growth note",
      "1.5 years" in _r["payback"]["reason"] and _r["payback"]["reason"].endswith("more investment underway"))


print()
print("PART Z: capital's OWN band is NEVER changed by the growth flag - "
      "only its reason gets ' - growth investment underway' appended")

_r = cee.check_capital_to_grow(
    "ZFLAG", as_of_date=_AS_OF, bundle=_bundle(_slow_income, _fast_balance2, cols=["2020-12-31", "2024-12-31"]))
# NTA earliest=10, NTA latest=25 -> delta=15; revenue delta=100 ->
# 15/100*100 = 15c -> Low band on the capital side, independent of
# payback's own separate calculation above.
check("Z1: capital band computed from main_cents normally (flag doesn't touch it)",
      _r["band"] == cee._capital_band_for_cents(_r["main_cents"]))
check("Z2: capital's own reason carries the growth note when the flag is ON",
      _r["reason"].endswith("growth investment underway"))

_r_noflag = cee.check_capital_to_grow(
    "ZNOFLAG", as_of_date=_AS_OF,
    bundle=_bundle(_sees_income, _sees_balance, cols=["2020-12-31", "2024-12-31"]))
check("Z3: no growth flag -> no growth note appended (unchanged from Part A/B)",
      not _r_noflag["reason"].endswith("growth investment underway"))


print()
print("=" * 70)
print(f"TASK 123B STAGE 1 RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
