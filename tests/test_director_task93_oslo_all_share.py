"""
TASK 93 (Director-directed, 4 Dec 2026) - Oslo All Share (OSEAX): a 6th
European universe, "same treatment as OMX Stockholm 30 everywhere",
EXCEPT its source - the Director's own instruction names Euronext's
XOSL download specifically (Oslo Bors became "Euronext Oslo" after
Euronext's 2019 acquisition; XOSL is its MIC code), not a Wikipedia
constituents table like DAX/CAC 40/AEX/SMI/OMX Stockholm 30.

ALL FIXTURES IN THIS FILE ARE SYNTHETIC - this sandbox has no outbound
network access, same disclosure as tests/test_part6_step6_1_european_
universes.py (the template this file follows for the fetch/fallback-
chain/currency checks).

Covers:
  1. symbol_mapping.to_yahoo_symbol()'s new EURONEXT_OSLO branch -
     idempotency, the stem transform, unknown exchange still raises.
  2. fcf_valuation_engine.trading_currency_for()'s new ".OL" -> "NOK"
     suffix entry.
  3. fetch_oseax() against a production-shaped CSV fixture, normalised
     to .OL; a row-count mismatch (too few/too many) stops the load.
  4. "Oslo All Share" is PUBLIC by default (same omission mechanism as
     OMX Stockholm 30 since TASK 2), and Top-200-EXCLUDED by the same
     derived non-US/non-AU rule (top100_engine.is_top200_excluded()).
  5. get_universe_pool()'s own live -> last-known-good -> "not
     scanning" fallback chain for "Oslo All Share".
  6. peer_context.market_for()'s new ".OL" -> "Norway" branch, and its
     own priority/all-universes dicts.
  7. NOK currency wiring: fcf_valuation_engine.FX_TO_USD_APPROX and
     capm_engine._DISCOUNT_TIER_FX_TO_USD_APPROX carry the SAME NOK
     rate (kept in sync by hand, same convention as every other
     currency); capm_engine.PERPETUAL_GROWTH_BY_CCY["NOK"] is the
     Norges Bank 2% citation; resolve_discount_rate_by_market_cap()
     for NOK falls through safely to the generic default risk-free
     fallback (no NOK-specific number was added - reported, not
     guessed, per the task's own instruction) with defaulted=True.
  8. quote_recorder.py's new MARKET_OSLO wiring (timezone, currency
     fallback, session window, ticker-suffix map, is_due_now(),
     _ALL_MARKETS membership) and scheduler_engine's own entry point.
  9. i18n "top100.country_norway" (EN+ES) and top100_render.
     _EUROPE_COUNTRIES carrying "Norway" (continental-Europe grouping,
     same as Sweden).
  10. compounder_ui's NOK currency-symbol entry.
  11. nightly_scan._EUROPE_YAHOO_SECTOR_UNIVERSES carries "Oslo All
      Share" (same Yahoo-sector precedence rule as the other five).

Run: python3 tests/test_director_task93_oslo_all_share.py
"""
import os
import sys
import tempfile
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

TESTVOL = tempfile.mkdtemp(prefix="task93_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL
os.environ.pop("PRIVATE_UNIVERSES", None)
os.environ.pop("TOP200_EXCLUDED_UNIVERSES", None)

import capm_engine  # noqa: E402
import compounder_ui  # noqa: E402
import fcf_valuation_engine  # noqa: E402
import i18n  # noqa: E402
import nightly_scan  # noqa: E402
import peer_context  # noqa: E402
import quote_recorder  # noqa: E402
import scan_store  # noqa: E402
import scanner_engine as se  # noqa: E402
import scheduler_engine  # noqa: E402
import symbol_mapping  # noqa: E402
import top100_engine  # noqa: E402
import top100_render  # noqa: E402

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


# ======================================================================
# PART 1: symbol_mapping.to_yahoo_symbol()'s new EURONEXT_OSLO branch.
# ======================================================================
check('to_yahoo_symbol("EQNR", "EURONEXT_OSLO") == "EQNR.OL"',
      symbol_mapping.to_yahoo_symbol("EQNR", "EURONEXT_OSLO") == "EQNR.OL")
check('to_yahoo_symbol("MOWI", "EURONEXT_OSLO") == "MOWI.OL"',
      symbol_mapping.to_yahoo_symbol("MOWI", "EURONEXT_OSLO") == "MOWI.OL")
check('to_yahoo_symbol("EQNR.OL", "EURONEXT_OSLO") == "EQNR.OL" (idempotent)',
      symbol_mapping.to_yahoo_symbol("EQNR.OL", "EURONEXT_OSLO") == "EQNR.OL")
check('a share-class dot still hyphenates under EURONEXT_OSLO (stem transform reused)',
      symbol_mapping.to_yahoo_symbol("ABC.D", "EURONEXT_OSLO") == "ABC-D.OL")
try:
    symbol_mapping.to_yahoo_symbol("X", "NOT_A_REAL_EXCHANGE")
    check("an unknown exchange still raises ValueError", False)
except ValueError:
    check("an unknown exchange still raises ValueError", True)


# ======================================================================
# PART 2: fcf_valuation_engine.trading_currency_for()'s new NOK suffix.
# ======================================================================
check('trading_currency_for("EQNR.OL") == "NOK"',
      fcf_valuation_engine.trading_currency_for("EQNR.OL") == "NOK")


# ======================================================================
# PART 3: fetch_oseax() against a production-shaped CSV fixture, and
# the row-count mismatch guard.
# ======================================================================
_OSEAX_CANARY_SYMBOLS = ("EQNR", "DNB", "KOG", "MOWI", "KCC")

# TASK 93b follow-up (Director-directed, 10 Dec 2026, test-only fix):
# a hard-coded "03 Dec 2026" freshness date bit-rots exactly like the
# TASK 77 fixture did, once real time passes more than 5 weekdays
# beyond it - computed from "today" instead so this file never goes
# stale on its own.
import datetime  # noqa: E402

_TODAY_DATE_LINE = datetime.datetime.now(datetime.timezone.utc).strftime("%d %b %Y")


def _oseax_csv_text(tickers, date_line=None):
    """TASK 93a (Director review, 4 Dec 2026): the REAL Euronext XOSL
    file shape - 3 title lines before the header, ";"-delimited,
    Symbol/ISIN/Market/Currency/Turnover columns - replaces this
    file's own original fixture (a bare comma CSV with "Symbol"/
    "Sector" on row 1), which is exactly the oversimplified shape the
    Director's review found doesn't match the real download at all
    (see tests/test_director_task93a_oseax_real_format.py for the
    dedicated, comprehensive coverage of that real shape - this
    function just needs to produce something fetch_oseax() actually
    accepts now). Always includes the 5 canary tickers, since fetch_
    oseax()'s own health check requires at least one of them present
    before it will trust ANY fixture, real-shaped or not."""
    lines = [
        "European Equities", date_line or _TODAY_DATE_LINE,
        "All datapoints provided as of end of last active trading day",
        "Symbol;ISIN;Name;Market;Currency;Turnover",
    ]
    for t in _OSEAX_CANARY_SYMBOLS:
        lines.append(f"{t};NO0010000000;{t} Company;Oslo Børs;NOK;1000000")
    for i, t in enumerate(tickers):
        lines.append(f"{t};NO00200{i:05d};Company {t};Oslo Børs;NOK;{100000 + i}")
    return "\n".join(lines)


class _FakeResp:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


_oseax_tickers_in = [f"OS{i:03d}" for i in range(195)]  # + 5 canaries = 200 total

# TASK 93a (Director review, 4 Dec 2026): the failure-mode checks below
# (too few/too many/network failure) run BEFORE the success check -
# fetch_oseax() now falls back to source_health_store's own last-
# known-good on a failed health check (same style as fetch_asx_
# listed_companies()), so once a success has been recorded, a LATER
# failure no longer returns bare None at all - it returns that last-
# known-good instead (see tests/test_director_task93a_oseax_real_
# format.py's own PART 4 for that fallback behaviour, verified
# directly). These three checks need a genuinely EMPTY source_health_
# store (nothing has ever succeeded yet) to test the bare-None path,
# so they must run first in this file.
_too_few_csv = _oseax_csv_text([f"OS{i:03d}" for i in range(10)])
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp(_too_few_csv)
    se.fetch_oseax.clear()
    _df_too_few = se.fetch_oseax()
check("fetch_oseax(): 15 rows (10 + 5 canaries, below min_rows=150) returns None - "
      "never a partial list (nothing to fall back to yet)",
      _df_too_few is None)

_too_many_csv = _oseax_csv_text([f"OS{i:04d}" for i in range(400)])
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp(_too_many_csv)
    se.fetch_oseax.clear()
    _df_too_many = se.fetch_oseax()
check("fetch_oseax(): 405 rows (above max_rows=260) returns None too (nothing to "
      "fall back to yet)",
      _df_too_many is None)

with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.side_effect = RuntimeError("network unavailable")
    se.fetch_oseax.clear()
    _df_network_fail_first = se.fetch_oseax()
check("fetch_oseax(): a network failure with nothing ever recorded yet returns "
      "None, never raises",
      _df_network_fail_first is None)

_oseax_csv = _oseax_csv_text(_oseax_tickers_in)
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp(_oseax_csv)
    se.fetch_oseax.clear()
    _df_oseax = se.fetch_oseax()
check("fetch_oseax(): 200-row (195 + 5 canaries) production-shaped CSV fixture -> "
      "200 tickers, all normalised to .OL",
      _df_oseax is not None and len(_df_oseax) == 200
      and {f"{t}.OL" for t in _oseax_tickers_in} <= set(_df_oseax["Ticker"]))
check("fetch_oseax(): Sector is None for every row (the real Euronext file carries "
      "no Sector/Industry column at all)",
      _df_oseax is not None and _df_oseax["Sector"].isna().all())

with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.side_effect = RuntimeError("network unavailable")
    se.fetch_oseax.clear()
    _df_network_fail = se.fetch_oseax()
check("fetch_oseax(): a network failure now falls back to the just-recorded "
      "last-known-good (200 rows), never raises",
      _df_network_fail is not None and len(_df_network_fail) == 200)


# ======================================================================
# PART 4: public by default + Top-200-excluded by the derived rule.
# ======================================================================
check('"Oslo All Share" is public by default (same omission mechanism as OMX Stockholm 30)',
      not scan_store.is_private_universe("Oslo All Share"))
check('"Oslo All Share" is Top-200-excluded by the derived non-US/non-AU rule '
      "(env var unset)",
      top100_engine.is_top200_excluded("Oslo All Share"))
check('"OMX Stockholm 30" is unaffected - still public, still Top-200-excluded',
      not scan_store.is_private_universe("OMX Stockholm 30")
      and top100_engine.is_top200_excluded("OMX Stockholm 30"))


# ======================================================================
# PART 5: get_universe_pool()'s own live -> last-known-good -> "not
# scanning" fallback chain for "Oslo All Share".
# ======================================================================
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp(_oseax_csv)
    se.fetch_oseax.clear()
    df_live, label_live = se.get_universe_pool("Europe", "Oslo All Share")
check("get_universe_pool('Europe', 'Oslo All Share') resolves live and labels it as such",
      df_live is not None and len(df_live) == 200 and "live" in label_live.lower()
      and "Euronext" in label_live)

with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.side_effect = RuntimeError("network unavailable")
    se.fetch_oseax.clear()
    df_fallback, label_fallback = se.get_universe_pool("Europe", "Oslo All Share")
check("a failed live fetch falls back to the just-saved last-known-good list, not None",
      df_fallback is not None and len(df_fallback) == 200)

with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.side_effect = RuntimeError("network unavailable")
    se.fetch_oseax.clear()
    # A fresh slug with nothing ever saved (SMI, untouched by this file)
    # proves the "not scanning" end of the chain still works generically.
    se.fetch_smi.clear()
    df_none, label_none = se.get_universe_pool("Europe", "SMI")
check('a universe with no live fetch and no last-known-good on file -> None, '
      '"not scanning" (fallback-chain end state still intact)',
      df_none is None and "not scanning" in label_none)


# ======================================================================
# PART 6: peer_context's new ".OL" -> "Norway" branch + priority dicts.
# ======================================================================
check('peer_context.market_for("EQNR.OL") == "Norway"',
      peer_context.market_for("EQNR.OL") == "Norway")
check('peer_context._MARKET_PRIORITY["Norway"] == ["Oslo All Share"]',
      peer_context._MARKET_PRIORITY["Norway"] == ["Oslo All Share"])
check('peer_context._MARKET_ALL_UNIVERSES["Norway"] == ["Oslo All Share"]',
      peer_context._MARKET_ALL_UNIVERSES["Norway"] == ["Oslo All Share"])


# ======================================================================
# PART 7: NOK currency wiring - FX approx kept in sync between
# fcf_valuation_engine/capm_engine, the Norges Bank perpetual-growth
# citation, and the deliberately-absent NOK risk-free branch.
# ======================================================================
check("fcf_valuation_engine.FX_TO_USD_APPROX['NOK'] and capm_engine._DISCOUNT_TIER_FX_"
      "TO_USD_APPROX['NOK'] are the SAME value (kept in sync by hand)",
      fcf_valuation_engine.FX_TO_USD_APPROX["NOK"]
      == capm_engine._DISCOUNT_TIER_FX_TO_USD_APPROX["NOK"])
check("capm_engine.PERPETUAL_GROWTH_BY_CCY['NOK'] == 2.0% (Norges Bank's own inflation "
      "target, a citable mandate, not a market estimate)",
      capm_engine.PERPETUAL_GROWTH_BY_CCY["NOK"] == 0.020)

_rate, _meta = capm_engine.resolve_discount_rate_by_market_cap(
    {"marketCap": 5_000_000_000}, "NOK")
check("resolve_discount_rate_by_market_cap() for NOK does not raise, and falls through to "
      "the GENERIC default risk-free fallback (no NOK-specific number was added, per the "
      "task's own 'do not guess' instruction) - correctly flagged defaulted=True",
      _rate > 0 and _meta["rf_source"] == "default" and _meta["defaulted"] is True)
check("the NOK size-premium tier itself is NOT defaulted (its own FX rate IS wired) - only "
      "the risk-free RATE falls back, nothing else silently degrades",
      _meta["market_cap_missing"] is False)


# ======================================================================
# PART 8: quote_recorder.py's new MARKET_OSLO wiring + scheduler entry
# point.
# ======================================================================
check("quote_recorder.MARKET_OSLO is in _ALL_MARKETS",
      quote_recorder.MARKET_OSLO in quote_recorder._ALL_MARKETS)
check("quote_recorder._MARKET_CURRENCY_FALLBACK[MARKET_OSLO] == 'NOK'",
      quote_recorder._MARKET_CURRENCY_FALLBACK[quote_recorder.MARKET_OSLO] == "NOK")
check('quote_recorder._market_for_ticker("EQNR.OL") == MARKET_OSLO',
      quote_recorder._market_for_ticker("EQNR.OL") == quote_recorder.MARKET_OSLO)

import datetime  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

_mid_session = datetime.datetime(2026, 12, 4, 11, 0, tzinfo=ZoneInfo("Europe/Oslo"))
check("is_due_now(MARKET_OSLO) is True at 11:00 Oslo local time on a weekday",
      quote_recorder.is_due_now(quote_recorder.MARKET_OSLO, now=_mid_session))
_before_open = datetime.datetime(2026, 12, 4, 8, 0, tzinfo=ZoneInfo("Europe/Oslo"))
check("is_due_now(MARKET_OSLO) is False at 08:00 Oslo local time (before the 09:00 open)",
      not quote_recorder.is_due_now(quote_recorder.MARKET_OSLO, now=_before_open))
_weekend = datetime.datetime(2026, 12, 5, 11, 0, tzinfo=ZoneInfo("Europe/Oslo"))  # Saturday
check("is_due_now(MARKET_OSLO) is False on a Saturday",
      not quote_recorder.is_due_now(quote_recorder.MARKET_OSLO, now=_weekend))

with mock.patch.object(quote_recorder, "run_oslo_recorder") as _mock_run:
    scheduler_engine._run_quote_recorder_oslo(log=lambda *a, **k: None)
check("scheduler_engine._run_quote_recorder_oslo() calls quote_recorder.run_oslo_recorder()",
      _mock_run.called)


# ======================================================================
# PART 9: i18n country label (EN+ES) + top100_render's Europe grouping.
# ======================================================================
check('i18n.t("top100.country_norway", "en") == "Norway"',
      i18n.t("top100.country_norway", "en") == "Norway")
check('i18n.t("top100.country_norway", "es") == "Noruega"',
      i18n.t("top100.country_norway", "es") == "Noruega")
check('top100_render._EUROPE_COUNTRIES includes "Norway" (same continental-Europe '
      "grouping as Sweden - never a standalone tab like UK/Canada/Japan)",
      "Norway" in top100_render._EUROPE_COUNTRIES)


# ======================================================================
# PART 10: compounder_ui's NOK currency symbol.
# ======================================================================
check('compounder_ui._CURRENCY_SYMBOL_BY_CODE["NOK"] == "NOK "',
      compounder_ui._CURRENCY_SYMBOL_BY_CODE["NOK"] == "NOK ")
check('compounder_ui._currency_symbol_for_ticker("EQNR.OL") == "NOK "',
      compounder_ui._currency_symbol_for_ticker("EQNR.OL") == "NOK ")


# ======================================================================
# PART 11: nightly_scan's Yahoo-sector precedence rule.
# ======================================================================
check('"Oslo All Share" is in nightly_scan._EUROPE_YAHOO_SECTOR_UNIVERSES (same '
      "precedence rule as the other five European universes)",
      "Oslo All Share" in nightly_scan._EUROPE_YAHOO_SECTOR_UNIVERSES)


print()
print(f"PASS={passed} FAIL={failed}")
sys.exit(1 if failed else 0)
