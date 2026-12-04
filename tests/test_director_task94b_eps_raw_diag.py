"""
TASK 94b-diag (Director-directed, owner priority, 4 Dec 2026) - raw
Yahoo fundamentals-timeseries diagnostic for the EPS-row mystery TASK
94/94a didn't fully explain.

EVIDENCE: from a real browser, yfinance's own timeseries request for
PEP (all 103 income keys, same URL shape as yfinance 1.8.0's
Financials._get_financials_time_series()) returns 42 rows with data,
INCLUDING annualBasicEPS, annualDilutedEPS, annualBasicAverageShares,
annualDilutedAverageShares (4 values each, 2022-2025). On Railway,
[eps_diag] PEP (09:08 UTC 4 Dec) shows n_income_rows=38 with exactly
those 4 rows missing, plus a 2021-12-31 column the browser no longer
gets. Our own code does not strip them (_fetch_yfinance_statements
passes tk.income_stmt through unmodified) - so Railway receives a
different payload from Yahoo than a browser does, for a reason not yet
known. No fix yet - this adds the raw-payload logging needed to find
out, and nothing else.

FIX (fundamentals_data.py):
  - _eps_raw_diag_url(ticker, types) - builds the exact fundamentals-
    timeseries URL yfinance's own _get_financials_time_series() builds
    (same endpoint, same period1=2016-12-31/period2=now(UTC).ceil("D")),
    for whichever `type=` list is asked for.
  - _fetch_eps_raw_timeseries(url) - ONE direct GET via yfinance's own
    session/cookie/crumb path (yfinance.data.YfData(), a process-wide
    singleton - the SAME instance tk.income_stmt already uses). A thin,
    separately-mockable wrapper so no test here ever makes a real
    network call.
  - _eps_raw_diag_parse_types(response_text) - {type: [entry, ...]}
    from one fundamentals-timeseries JSON body, {} on any malformed
    shape (never raises).
  - _log_eps_raw_diag(ticker) - two GETs (the 4 narrow EPS-diagnostic
    types, then all 103 yfinance income keys as ONE single URL - not
    yfinance's own chunked fallback), printing "[eps_raw] ..." then
    "[eps_raw_full] ..." - each independently wrapped in try/except so
    an HTTP error or raised exception on either call logs an http=error
    line instead of silently vanishing or taking the other call down.
  - _log_eps_diag() now also calls _log_eps_raw_diag(ticker) (wrapped
    in its own try/except too), after printing its own existing
    [eps_diag] line unchanged.
  - auto_compounder_engine.ENGINE_VERSION bumped 56 -> 57 (TASK 94/94a
    changed this module's own output shape without ever bumping it -
    see that constant's own comment block).

Exact log line formats (PART 1 below proves these against a fixture):
  [eps_raw] <T> http=<status> types=<type:value_count,...> dates=<type:first..last asOfDate,...>
  [eps_raw_full] <T> http=<status> returned_types=<n> with_data=<n> has_BasicEPS=<bool> has_DilutedAverageShares=<bool> url_len=<n> fundamentals_use_chunked=<bool>
  (either line, on a raised exception or non-200/malformed body instead:)
  [eps_raw] <T> http=error error=<ExceptionType>: <message>
  [eps_raw_full] <T> http=error error=<ExceptionType>: <message>

Covers:
  PART 1: _eps_raw_diag_url() - correct endpoint/type list/period1
          (literal 2016-12-31 UTC)/period2 (now, UTC, ceiled to day).
  PART 2: _eps_raw_diag_parse_types() - well-formed payload parses
          correctly; malformed/empty/non-JSON bodies degrade to {}
          without raising.
  PART 3: _log_eps_raw_diag() mocked at _fetch_eps_raw_timeseries -
          EPS present (both calls return real data) -> correct
          [eps_raw]/[eps_raw_full] lines, has_BasicEPS/has_
          DilutedAverageShares True, fundamentals_use_chunked read
          live off the real YfData singleton.
  PART 4: EPS absent (both calls succeed but the narrow/full payloads
          carry no annualBasicEPS/annualDilutedAverageShares data) ->
          has_BasicEPS=False/has_DilutedAverageShares=False, counts 0.
  PART 5: HTTP error (a non-200 response with an unparseable body) ->
          http=<status> logged, types={}/returned_types=0, never
          raises.
  PART 6: exception (the GET itself raises) -> http=error line logged
          for each call independently; one call raising never skips
          or breaks the other.
  PART 7: _log_eps_diag() integration - _log_eps_raw_diag(ticker)
          called exactly once with the right ticker after the
          existing [eps_diag] line is printed unchanged; a forced
          exception inside _log_eps_raw_diag is swallowed by _log_eps_
          diag's own try/except (page/bundle untouched, verified via
          get_bundle() returning the same, unaffected result either
          way).
  PART 8: auto_compounder_engine.ENGINE_VERSION bumped to >= 57.

Full suite, 0 failures required alongside this file.

Run: python3 tests/test_director_task94b_eps_raw_diag.py
"""
import contextlib
import io
import json
import os
import sys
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


import pandas as pd

import fundamentals_data as fd
import auto_compounder_engine as ace
from yfinance import const as yf_const
from yfinance.data import YfData


class _FakeResponse:
    def __init__(self, status_code, text):
        self.status_code = status_code
        self.text = text


def _ts_payload(types_with_entries):
    """Builds a fundamentals-timeseries-shaped JSON body: {type: [{asOfDate,
    reportedValue}, ...]}, plus a "timestamp"/"meta" key every real result
    item also carries (must be ignored by the parser, not mistaken for a
    type)."""
    item = {"timestamp": [1, 2, 3, 4], "meta": {"symbol": ["TEST"]}}
    item.update(types_with_entries)
    return json.dumps({"timeseries": {"result": [item]}})


def _entries(dates_values):
    return [
        {"asOfDate": d, "reportedValue": {"raw": v, "fmt": str(v)}}
        for d, v in dates_values
    ]


# ======================================================================
# PART 1: _eps_raw_diag_url()
# ======================================================================
print("PART 1: _eps_raw_diag_url()")

_url = fd._eps_raw_diag_url("PEP", ("annualBasicEPS", "annualDilutedEPS"))
check("1a: endpoint + symbol correct",
      _url.startswith("https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/PEP?symbol=PEP"))
check("1b: type= carries the exact types given, comma-joined",
      "type=annualBasicEPS,annualDilutedEPS" in _url)
check("1c: period1 is the literal 2016-12-31 UTC timestamp (1483142400)",
      "period1=1483142400" in _url)
_now_ts = int(pd.Timestamp.now("UTC").ceil("D").timestamp())
_period2 = int(_url.split("period2=")[1])
check("1d: period2 is 'now' (UTC, ceiled to day) - within 1 day of the test's own clock",
      abs(_period2 - _now_ts) <= 86400)

_full_types = tuple("annual" + k for k in yf_const.fundamentals_keys["financials"])
check("1e: the full 103-key list matches yfinance's own income keys, 'annual'-prefixed",
      len(_full_types) == 103 and _full_types[0] == "annual" + yf_const.fundamentals_keys["financials"][0])

# ======================================================================
# PART 2: _eps_raw_diag_parse_types()
# ======================================================================
print("PART 2: _eps_raw_diag_parse_types()")

_good_body = _ts_payload({
    "annualBasicEPS": _entries([("2022-12-31", 1.1), ("2023-12-31", 1.2)]),
    "annualTotalRevenue": _entries([("2022-12-31", 100.0)]),
})
_parsed = fd._eps_raw_diag_parse_types(_good_body)
check("2a: both real types parsed, timestamp/meta excluded",
      set(_parsed.keys()) == {"annualBasicEPS", "annualTotalRevenue"})
check("2b: entry lists preserved intact", len(_parsed["annualBasicEPS"]) == 2)

check("2c: malformed JSON -> {} (never raises)", fd._eps_raw_diag_parse_types("not json{{{") == {})
check("2d: empty body -> {}", fd._eps_raw_diag_parse_types("") == {})
check("2e: well-formed JSON but no 'timeseries' key -> {}",
      fd._eps_raw_diag_parse_types(json.dumps({"foo": "bar"})) == {})
check("2f: 'result' present but empty list -> {}",
      fd._eps_raw_diag_parse_types(json.dumps({"timeseries": {"result": []}})) == {})

# ======================================================================
# PART 3: EPS present - both calls return real data.
# ======================================================================
print("PART 3: _log_eps_raw_diag() - EPS present")

_narrow_body = _ts_payload({
    "annualBasicEPS": _entries([("2022-12-31", 5.1), ("2023-12-31", 5.5), ("2024-12-31", 6.0), ("2025-12-31", 6.4)]),
    "annualDilutedEPS": _entries([("2022-12-31", 5.0), ("2023-12-31", 5.4)]),
    "annualDilutedAverageShares": _entries([("2022-12-31", 1000.0)]),
    "annualTotalRevenue": _entries([("2022-12-31", 9000.0)]),
})
_full_body = _ts_payload({
    "annualBasicEPS": _entries([("2022-12-31", 5.1)]),
    "annualDilutedAverageShares": _entries([("2022-12-31", 1000.0)]),
    "annualNetIncome": _entries([("2022-12-31", 500.0)]),
})

YfData().fundamentals_use_chunked = False

with mock.patch.object(fd, "_fetch_eps_raw_timeseries",
                        side_effect=[_FakeResponse(200, _narrow_body), _FakeResponse(200, _full_body)]):
    _buf = io.StringIO()
    with contextlib.redirect_stdout(_buf):
        fd._log_eps_raw_diag("PEP")
_out = _buf.getvalue()
_raw_line = next(l for l in _out.splitlines() if l.startswith("[eps_raw] "))
_full_line = next(l for l in _out.splitlines() if l.startswith("[eps_raw_full] "))

check("3a: [eps_raw] line has http=200", "http=200" in _raw_line)
check("3b: [eps_raw] types= carries each type's value_count",
      "annualBasicEPS:4" in _raw_line and "annualDilutedEPS:2" in _raw_line
      and "annualDilutedAverageShares:1" in _raw_line and "annualTotalRevenue:1" in _raw_line)
check("3c: [eps_raw] dates= carries first..last asOfDate per type",
      "annualBasicEPS:2022-12-31..2025-12-31" in _raw_line)
check("3d: [eps_raw_full] has http=200", "http=200" in _full_line)
check("3e: [eps_raw_full] returned_types=3", "returned_types=3" in _full_line)
check("3f: [eps_raw_full] with_data=3 (every type in this fixture has entries)", "with_data=3" in _full_line)
check("3g: [eps_raw_full] has_BasicEPS=True", "has_BasicEPS=True" in _full_line)
check("3h: [eps_raw_full] has_DilutedAverageShares=True", "has_DilutedAverageShares=True" in _full_line)
check("3i: [eps_raw_full] url_len matches the real full-103-key URL length",
      f"url_len={len(fd._eps_raw_diag_url('PEP', tuple('annual' + k for k in yf_const.fundamentals_keys['financials'])))}" in _full_line)
check("3j: [eps_raw_full] fundamentals_use_chunked=False reflects the live YfData singleton",
      "fundamentals_use_chunked=False" in _full_line)

YfData().fundamentals_use_chunked = True
with mock.patch.object(fd, "_fetch_eps_raw_timeseries",
                        side_effect=[_FakeResponse(200, _narrow_body), _FakeResponse(200, _full_body)]):
    _buf3b = io.StringIO()
    with contextlib.redirect_stdout(_buf3b):
        fd._log_eps_raw_diag("PEP")
_full_line_chunked = next(l for l in _buf3b.getvalue().splitlines() if l.startswith("[eps_raw_full] "))
check("3k: fundamentals_use_chunked=True reflected when the singleton flag is True",
      "fundamentals_use_chunked=True" in _full_line_chunked)
YfData().fundamentals_use_chunked = False

# ======================================================================
# PART 4: EPS absent - both calls succeed but carry no EPS/avg-shares data.
# ======================================================================
print("PART 4: _log_eps_raw_diag() - EPS absent")

_narrow_absent = _ts_payload({"annualTotalRevenue": _entries([("2022-12-31", 9000.0)])})
_full_absent = _ts_payload({"annualNetIncome": _entries([("2022-12-31", 500.0)])})

with mock.patch.object(fd, "_fetch_eps_raw_timeseries",
                        side_effect=[_FakeResponse(200, _narrow_absent), _FakeResponse(200, _full_absent)]):
    _buf4 = io.StringIO()
    with contextlib.redirect_stdout(_buf4):
        fd._log_eps_raw_diag("WMS")
_out4 = _buf4.getvalue()
_raw4 = next(l for l in _out4.splitlines() if l.startswith("[eps_raw] "))
_full4 = next(l for l in _out4.splitlines() if l.startswith("[eps_raw_full] "))

check("4a: [eps_raw] only lists the type actually present (annualTotalRevenue)",
      "annualTotalRevenue:1" in _raw4 and "annualBasicEPS" not in _raw4)
check("4b: [eps_raw_full] returned_types=1", "returned_types=1" in _full4)
check("4c: [eps_raw_full] has_BasicEPS=False", "has_BasicEPS=False" in _full4)
check("4d: [eps_raw_full] has_DilutedAverageShares=False", "has_DilutedAverageShares=False" in _full4)

# ======================================================================
# PART 5: HTTP error - a non-200 response with an unparseable body.
# ======================================================================
print("PART 5: _log_eps_raw_diag() - HTTP error response")

with mock.patch.object(fd, "_fetch_eps_raw_timeseries",
                        side_effect=[_FakeResponse(404, "Not Found"), _FakeResponse(500, "Internal Server Error")]):
    _buf5 = io.StringIO()
    with contextlib.redirect_stdout(_buf5):
        fd._log_eps_raw_diag("ZZZZ")
_out5 = _buf5.getvalue()
_raw5 = next(l for l in _out5.splitlines() if l.startswith("[eps_raw] "))
_full5 = next(l for l in _out5.splitlines() if l.startswith("[eps_raw_full] "))
check("5a: [eps_raw] reports http=404", "http=404" in _raw5)
check("5b: [eps_raw] types= is empty (unparseable body -> {})", "types=" in _raw5 and "types=annual" not in _raw5)
check("5c: [eps_raw_full] reports http=500", "http=500" in _full5)
check("5d: [eps_raw_full] returned_types=0", "returned_types=0" in _full5)

# ======================================================================
# PART 6: exception - the GET itself raises.
# ======================================================================
print("PART 6: _log_eps_raw_diag() - raised exception")


def _raise_conn_error(url):
    raise ConnectionError("simulated network failure")


with mock.patch.object(fd, "_fetch_eps_raw_timeseries", side_effect=_raise_conn_error):
    _buf6 = io.StringIO()
    with contextlib.redirect_stdout(_buf6):
        fd._log_eps_raw_diag("AAPL")
_out6 = _buf6.getvalue()
_lines6 = [l for l in _out6.splitlines() if l.startswith("[eps_raw")]
check("6a: exactly 2 lines printed (narrow + full), neither call takes the other down",
      len(_lines6) == 2)
check("6b: [eps_raw] line reports http=error with the exception type",
      any(l.startswith("[eps_raw] ") and "http=error" in l and "ConnectionError" in l for l in _lines6))
check("6c: [eps_raw_full] line reports http=error with the exception type",
      any(l.startswith("[eps_raw_full] ") and "http=error" in l and "ConnectionError" in l for l in _lines6))

# One call succeeds, the other raises - independence confirmed both ways.
_calls = {"n": 0}


def _first_ok_second_raises(url):
    _calls["n"] += 1
    if _calls["n"] == 1:
        return _FakeResponse(200, _narrow_body)
    raise RuntimeError("second call fails")


with mock.patch.object(fd, "_fetch_eps_raw_timeseries", side_effect=_first_ok_second_raises):
    _buf6b = io.StringIO()
    with contextlib.redirect_stdout(_buf6b):
        fd._log_eps_raw_diag("MSFT")
_out6b = _buf6b.getvalue()
check("6d: narrow call's success is unaffected by the full call's later failure",
      "[eps_raw] MSFT http=200" in _out6b)
check("6e: full call's failure still logs its own http=error line",
      "[eps_raw_full] MSFT http=error" in _out6b and "RuntimeError" in _out6b)

# ======================================================================
# PART 7: _log_eps_diag() integration.
# ======================================================================
print("PART 7: _log_eps_diag() integration with _log_eps_raw_diag()")

_yf_income = pd.DataFrame(
    {
        pd.Timestamp("2026-06-30"): [100.0, 2.5, 2.4, 1000.0],
        pd.Timestamp("2025-06-30"): [90.0, 2.2, 2.1, 900.0],
    },
    index=["Net Income", "Basic EPS", "Diluted EPS", "Total Revenue"],
)


def _bundle(income=None, source="yfinance", statement_years=2):
    return {
        "income": income, "income_q": pd.DataFrame(), "info": {},
        "meta": {"source": source, "statement_years": statement_years},
    }


_raw_calls = []


def _tracking_raw_diag(ticker):
    _raw_calls.append(ticker)


with mock.patch.object(fd, "_log_eps_raw_diag", side_effect=_tracking_raw_diag):
    _buf7 = io.StringIO()
    with contextlib.redirect_stdout(_buf7):
        fd._log_eps_diag("PEP", _bundle(income=_yf_income))
_out7 = _buf7.getvalue()
check("7a: the existing [eps_diag] line still prints, unchanged format",
      "[eps_diag] PEP source=yfinance statement_years=2" in _out7)
check("7b: _log_eps_raw_diag called exactly once, with the same ticker", _raw_calls == ["PEP"])

# A forced exception inside _log_eps_raw_diag must not escape _log_eps_diag.
with mock.patch.object(fd, "_log_eps_raw_diag", side_effect=RuntimeError("forced raw-diag failure")):
    _raised7b = False
    _buf7b = io.StringIO()
    try:
        with contextlib.redirect_stdout(_buf7b):
            fd._log_eps_diag("PEP", _bundle(income=_yf_income))
    except Exception:
        _raised7b = True
check("7c: a forced exception inside _log_eps_raw_diag never escapes _log_eps_diag", not _raised7b)
check("7d: the [eps_diag] line still printed despite the forced raw-diag failure",
      "[eps_diag] PEP" in _buf7b.getvalue())

# get_bundle() integration - page/bundle unaffected either way.
class _FakeTk:
    def __init__(self):
        self.info = {}

    def history(self, **kwargs):
        return pd.DataFrame()

    @property
    def dividends(self):
        return pd.Series(dtype=float)


class _FakeYF:
    @staticmethod
    def Ticker(*_a, **_kw):
        return _FakeTk()


def _run_get_bundle(raw_diag_side_effect=None):
    with mock.patch.object(fd, "yf", _FakeYF()), \
         mock.patch.object(fd, "_fetch_yfinance_statements",
                            return_value=(_yf_income, pd.DataFrame(), pd.DataFrame())), \
         mock.patch.object(fd, "_overlay_fresh_price", side_effect=lambda info, tk, income=None: info), \
         mock.patch.object(fd, "_fetch_yfinance_quarterly_income", return_value=pd.DataFrame()), \
         mock.patch.object(fd, "_fetch_yfinance_quarterly_cashflow", return_value=pd.DataFrame()), \
         mock.patch.object(fd, "_write_cache"), \
         mock.patch.object(fd, "_log_eps_raw_diag", side_effect=raw_diag_side_effect), \
         mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop("EODHD_API_KEY", None)
        _buf = io.StringIO()
        with contextlib.redirect_stdout(_buf):
            bundle = fd.get_bundle("PEP", force_refresh=True)
        return bundle, _buf.getvalue()


_bundle_ok, _out_ok = _run_get_bundle(raw_diag_side_effect=None)
_bundle_fail, _out_fail = _run_get_bundle(raw_diag_side_effect=RuntimeError("forced"))
check("7e: get_bundle() returns a bundle either way", _bundle_ok is not None and _bundle_fail is not None)
check("7f: the bundle's own content is identical whether the raw diag succeeds or fails",
      _bundle_ok["meta"]["source"] == _bundle_fail["meta"]["source"] == "yfinance"
      and _bundle_ok["income"].equals(_bundle_fail["income"]))

# ======================================================================
# PART 8: ENGINE_VERSION bump.
# ======================================================================
print("PART 8: ENGINE_VERSION bump")

check("8: ENGINE_VERSION is >= 57 (bumped from 56 for TASK 94/94a's own "
      "output change, which never bumped it)", ace.ENGINE_VERSION >= 57)

# ======================================================================
print(f"\n{passed} passed, {failed} failed")
if failed:
    sys.exit(1)
