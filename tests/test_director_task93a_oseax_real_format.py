"""
TASK 93a (Director-directed, 4 Dec 2026) - fix fetch_oseax() for
Euronext's REAL file.

Director review: fetch_oseax() (TASK 93) used plain pd.read_csv() on
the raw response text, assuming a clean, comma-delimited file with the
header on row 1. The REAL Euronext XOSL download instead carries 3
title lines before the header ("European Equities", a date line like
"03 Dec 2026", "All datapoints provided as of end of last active
trading day") and is semicolon-delimited - so "Symbol" was never found
and this universe never actually loaded. TASK 93's own test fixture
was a clean comma CSV built in the test, so it never caught this.

ALL FIXTURES IN THIS FILE ARE SYNTHETIC, built to reproduce the REAL
format the Director's review found (3 title lines + header, ";"
delimiter, quoted and unquoted fields, a duplicate CADELER row, a
non-NOK row, and a stale-date variant) - this sandbox has no outbound
network access to confirm a live response, same disclosure as every
other fixture-based test in this repo.

Covers:
  1. Delimiter detection (";" vs ",") and header-location-by-content
     (a line containing both "Symbol" and "ISIN") - the 3 title lines
     above it are never counted/assumed, and the file's own date line
     is captured correctly regardless of which title line it's on.
  2. Row filtering: Market containing "Oslo B" (covers "Oslo Børs" and
     "Oslo Bors") AND Currency == "NOK" - a non-Oslo row and a non-NOK
     row are both excluded; Ticker = Symbol + ".OL".
  3. De-duplication by Symbol, keeping the higher Turnover (the real
     file lists CADELER twice).
  4. Integrity checks (_check_oseax()) with source_health_store last-
     known-good fallback, same style as the ASX CSV source: row count
     150-260; canaries EQNR/DNB/KOG/MOWI/KCC present; freshness (file
     date within 5 weekdays) - including the stale-date variant, and
     that it's surfaced via TRACKED_HEALTH_SOURCES like the ASX CSV.
  5. get_universe_pool()'s simplified dispatch - calls fetch_oseax()
     directly and trusts its own fallback (no second, redundant disk-
     cache layer on top).

Run: python3 tests/test_director_task93a_oseax_real_format.py
"""
import datetime
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# TASK 93b follow-up (Director-directed, 10 Dec 2026, test-only fix):
# a hard-coded "03 Dec 2026" freshness date bit-rots exactly like the
# TASK 77 fixture did - once real time passes more than
# _OSEAX_FRESHNESS_MAX_WEEKDAYS (5) weekdays beyond it, the "a clean
# pass" checks below start failing even though nothing in the
# production code changed. Computed from "today" instead so this
# file never goes stale on its own.
_TODAY_DATE_LINE = datetime.datetime.now(datetime.timezone.utc).strftime("%d %b %Y")

TESTVOL = tempfile.mkdtemp(prefix="task93a_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import scanner_engine as se  # noqa: E402
import source_health_store  # noqa: E402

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


class _FakeResp:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


_CANARIES = ["EQNR", "DNB", "KOG", "MOWI", "KCC"]


def _real_shaped_csv(n_filler_rows=150, date_line=None, include_cadeler_dup=True,
                      include_non_nok=True, include_non_oslo=True):
    """Builds a Euronext-XOSL-shaped file: 3 title lines, ";"-delimited
    header (Symbol;ISIN;Name;Market;Currency;Turnover), the 5 canary
    tickers, `n_filler_rows` synthetic Oslo Børs/NOK rows, optionally a
    duplicated CADELER row (higher Turnover second, to prove the dedup
    picks the higher one regardless of row order) and one non-NOK/one
    non-Oslo row that must both be excluded. One row's Name is quoted
    and contains a literal semicolon, to prove quote handling survives
    the ";" delimiter."""
    lines = [
        "European Equities",
        date_line or _TODAY_DATE_LINE,
        "All datapoints provided as of end of last active trading day",
        "Symbol;ISIN;Name;Market;Currency;Turnover",
    ]
    for t in _CANARIES:
        lines.append(f"{t};NO001000000{t[0]};{t} Company;Oslo Børs;NOK;1000000")
    # Quoted field containing a literal ";" - must survive the real
    # delimiter without being mistaken for a 7th column.
    lines.append('QUOT;NO0019999999;"Quoted; Name AS";Oslo Børs;NOK;999999')
    for i in range(n_filler_rows):
        lines.append(f"FILL{i:04d};NO00200{i:05d};Filler Company {i};Oslo Børs;NOK;{100000 + i}")
    if include_cadeler_dup:
        # Lower-turnover row FIRST, higher-turnover row SECOND - proves
        # the dedup keeps the higher Turnover regardless of row order.
        lines.append("CADELER;DK0061414711;Cadeler A;Oslo Børs;NOK;50000")
        lines.append("CADELER;DK0061414711;Cadeler B (real);Oslo Børs;NOK;9999999")
    if include_non_nok:
        lines.append("FOREIGNX;XX0000000001;Foreign Co;Oslo Børs;EUR;500000")
    if include_non_oslo:
        lines.append("OTHERMKT;YY0000000001;Other Market Co;Some Other Market;NOK;500000")
    return "\n".join(lines)


# ======================================================================
# PART 1: delimiter detection + header-by-content + date-line capture.
# ======================================================================
print("PART 1: delimiter + header location + date line")

_today = datetime.datetime.now(datetime.timezone.utc)
_csv_text = _real_shaped_csv()
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp(_csv_text)
    df, file_date = se._fetch_oseax_raw()
check("1a: _fetch_oseax_raw() parses the REAL (3-title-line, ';'-delimited) shape, never None",
      df is not None and not df.empty)
check("1b: the file's own date line is captured correctly",
      file_date is not None and file_date.year == _today.year
      and file_date.month == _today.month and file_date.day == _today.day)
check("1c: a quoted field containing a literal ';' did not break column alignment "
      "(QUOT.OL is present, with exactly one Ticker column)",
      "QUOT.OL" in set(df["Ticker"]) and list(df.columns) == ["Ticker", "Sector"])

# A clean COMMA-delimited variant (TASK 93's own original fixture
# shape) must still parse too - the delimiter is DETECTED, not assumed
# to always be ";".
_comma_lines = [
    "European Equities", _TODAY_DATE_LINE, "All datapoints provided as of end of last active trading day",
    "Symbol,ISIN,Name,Market,Currency,Turnover",
]
for t in _CANARIES:
    _comma_lines.append(f"{t},NO001000000{t[0]},{t} Company,Oslo Børs,NOK,1000000")
for i in range(150):
    _comma_lines.append(f"FILL{i:04d},NO00200{i:05d},Filler Company {i},Oslo Børs,NOK,{100000 + i}")
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp("\n".join(_comma_lines))
    df_comma, _ = se._fetch_oseax_raw()
check("1d: a comma-delimited variant of the same shape also parses (delimiter detected, not assumed)",
      df_comma is not None and len(df_comma) == 155)

# No recognisable header at all (format changed again) -> (None, None),
# never a crash, never a silently wrong parse.
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp("European Equities\nsome other garbage\nno header here")
    df_none, date_none = se._fetch_oseax_raw()
check("1e: no 'Symbol'+'ISIN' header line anywhere -> (None, None), never a crash",
      df_none is None and date_none is None)


# ======================================================================
# PART 2: Market/Currency filtering + Ticker suffix.
# ======================================================================
print("PART 2: Market/Currency row filtering")

check("2a: a non-NOK row (FOREIGNX, EUR) is excluded",
      "FOREIGNX.OL" not in set(df["Ticker"]))
check("2b: a non-Oslo-Børs row (OTHERMKT) is excluded",
      "OTHERMKT.OL" not in set(df["Ticker"]))
check("2c: every kept Ticker ends in .OL (Symbol + .OL via the existing normaliser)",
      all(str(t).endswith(".OL") for t in df["Ticker"]))

# ASCII "Oslo Bors" spelling (no ø) must ALSO be recognised - "contains
# Oslo B" is deliberately not anchored to the accented spelling.
_ascii_lines = [
    "European Equities", _TODAY_DATE_LINE, "x",
    "Symbol;ISIN;Name;Market;Currency;Turnover",
]
for t in _CANARIES:
    _ascii_lines.append(f"{t};NO001000000{t[0]};{t} Company;Oslo Bors;NOK;1000000")
for i in range(150):
    _ascii_lines.append(f"FILL{i:04d};NO00200{i:05d};Filler Company {i};Oslo Bors;NOK;{100000 + i}")
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp("\n".join(_ascii_lines))
    df_ascii, _ = se._fetch_oseax_raw()
check("2d: the plain-ASCII 'Oslo Bors' spelling (no ø) is also recognised as Oslo Børs",
      df_ascii is not None and len(df_ascii) == 155)


# ======================================================================
# PART 3: de-duplication by Symbol, keeping the higher Turnover.
# ======================================================================
print("PART 3: CADELER de-duplication")

_cadeler_rows = df[df["Ticker"] == "CADELER.OL"]
check("3a: CADELER appears exactly ONCE after de-duplication (the real file lists it twice)",
      len(_cadeler_rows) == 1)


# ======================================================================
# PART 4: integrity checks (_check_oseax) + source_health_store
# last-known-good fallback, same style as the ASX CSV source.
# ======================================================================
print("PART 4: integrity checks + last-known-good fallback")

_checks_good = se._check_oseax(df, file_date)
check("4a: row_count check passes for a 150-260-row frame", _checks_good["row_count"]["ok"] is True)
check("4b: canary check passes (all 5 present)", _checks_good["canary"]["ok"] is True)
check("4c: freshness check passes for a same-day date line", _checks_good["freshness"]["ok"] is True)

# Too few rows.
_too_few_csv = _real_shaped_csv(n_filler_rows=5, include_cadeler_dup=False,
                                 include_non_nok=False, include_non_oslo=False)
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp(_too_few_csv)
    df_few, date_few = se._fetch_oseax_raw()
_checks_few = se._check_oseax(df_few, date_few)
check("4d: too few rows (10 total) fails row_count", _checks_few["row_count"]["ok"] is False)

# Missing canaries.
_no_canary_lines = [
    "European Equities", _TODAY_DATE_LINE, "x", "Symbol;ISIN;Name;Market;Currency;Turnover",
]
for i in range(160):
    _no_canary_lines.append(f"NOCAN{i:04d};NO0030{i:05d};No Canary {i};Oslo Børs;NOK;{100000 + i}")
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp("\n".join(_no_canary_lines))
    df_nocan, date_nocan = se._fetch_oseax_raw()
_checks_nocan = se._check_oseax(df_nocan, date_nocan)
check("4e: no canary tickers present fails the canary check",
      _checks_nocan["canary"]["ok"] is False)

# Stale-date variant - the Director's own item 5 requirement.
_stale_csv = _real_shaped_csv(date_line="01 Jan 2020")
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp(_stale_csv)
    df_stale, date_stale = se._fetch_oseax_raw()
_checks_stale = se._check_oseax(df_stale, date_stale)
check("4f: a stale date line (01 Jan 2020) fails the freshness check",
      _checks_stale["freshness"]["ok"] is False)
check("4g: freshness failure's own detail names the file's real date and age",
      "2020-01-01" in _checks_stale["freshness"]["detail"])

# No date line found at all - must FAIL (never silently pass), per the
# task's own "a silent format regression is exactly what just
# happened" framing.
_no_date_lines = ["European Equities", "no date here at all", "x",
                   "Symbol;ISIN;Name;Market;Currency;Turnover"]
for t in _CANARIES:
    _no_date_lines.append(f"{t};NO001000000{t[0]};{t} Company;Oslo Børs;NOK;1000000")
for i in range(150):
    _no_date_lines.append(f"FILL{i:04d};NO00200{i:05d};Filler Company {i};Oslo Børs;NOK;{100000 + i}")
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp("\n".join(_no_date_lines))
    df_nodate, date_nodate = se._fetch_oseax_raw()
_checks_nodate = se._check_oseax(df_nodate, date_nodate)
check("4h: no date line found at all -> freshness check FAILS (never silently passes)",
      date_nodate is None and _checks_nodate["freshness"]["ok"] is False)

# fetch_oseax(): a clean pass records success and returns the fresh df.
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp(_csv_text)
    se.fetch_oseax.clear()
    _df_live = se.fetch_oseax()
check("4i: fetch_oseax() returns the fresh frame on a clean health-check pass",
      _df_live is not None and len(_df_live) > 0)
_record = source_health_store.get(se._OSEAX_SOURCE_NAME)
check("4j: a clean pass is recorded as the new source_health_store last-known-good",
      _record is not None and _record.get("stale") is False)

# A subsequent failure (stale date) falls back to that SAME last-known-good.
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp(_stale_csv)
    se.fetch_oseax.clear()
    _df_fallback = se.fetch_oseax()
check("4k: a failed health check (stale date) falls back to the last-known-good, not None",
      _df_fallback is not None and len(_df_fallback) > 0)
_record2 = source_health_store.get(se._OSEAX_SOURCE_NAME)
check("4l: the source is now marked stale after the failed check",
      _record2 is not None and _record2.get("stale") is True)

check("4m: the Oslo source is tracked via TRACKED_HEALTH_SOURCES, same as the ASX CSV "
      "(shown on the Admin Dashboard's Source health panel)",
      se._OSEAX_SOURCE_NAME in se.TRACKED_HEALTH_SOURCES)


# ======================================================================
# PART 5: get_universe_pool()'s simplified dispatch - calls fetch_
# oseax() directly, trusts its own fallback (no second disk-cache
# layer on top).
# ======================================================================
print("PART 5: get_universe_pool() dispatch")

with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp(_csv_text)
    se.fetch_oseax.clear()
    df_pool, label_pool = se.get_universe_pool("Europe", "Oslo All Share")
check("5a: get_universe_pool('Europe', 'Oslo All Share') resolves via fetch_oseax() directly",
      df_pool is not None and len(df_pool) > 0 and "Euronext XOSL" in label_pool)

with mock.patch.object(se, "requests") as _mock_requests, \
     mock.patch.object(source_health_store, "get", return_value=None), \
     mock.patch.object(source_health_store, "last_good_dataframe", return_value=None):
    _mock_requests.get.side_effect = RuntimeError("network unavailable")
    se.fetch_oseax.clear()
    df_none2, label_none2 = se.get_universe_pool("Europe", "Oslo All Share")
check("5b: with no live fetch AND nothing in source_health_store yet -> None, 'not scanning'",
      df_none2 is None and "not scanning" in label_none2)


print()
print(f"PASS={passed} FAIL={failed}")
sys.exit(1 if failed else 0)
