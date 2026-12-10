"""
TASK 93b (Director-directed, owner priority, 5 Dec 2026) - fix the
Oslo All Share (OSEAX) date-line search for the REAL live file shape.

Verified live 5 Dec 10:59 UTC: "Euronext XOSL download (Oslo All
Share) failed health check (fetch/parse failed) - serving last-known-
good instead" -> no tickers, no last-known-good (first-ever run, so
there was nothing to fall back to).

ROOT CAUSE (confirmed in code, not guessed): the REAL file has the
HEADER FIRST (line 1: "Name;ISIN;Symbol;Market;..."), THEN the title
block - "European Equities" (line 2), the date line e.g. "21 Oct 2026"
(line 3), "All datapoints provided as of end of last active trading
day." (line 4) - THEN the data rows. TASK 93a's own fix searched
lines[:header_idx] for the date line - since header_idx is 0 for this
real shape, lines[:0] is ALWAYS an empty list, so the date line was
NEVER found, every single time, regardless of file content. (TASK
93a's own test fixture happened to put the title block BEFORE the
header - a DIFFERENT, unverified assumption about the file's layout -
which is exactly why this bug wasn't caught then.)

A second, related problem: since the title lines now land AFTER the
header (lines 2-4), pandas parses them as short, mostly-blank DATA
ROWS once that header is used to start the real parse - with no real
Symbol or ISIN value on any of them.

FIXES (scanner_engine.py, _fetch_oseax_raw()):
  1. Search the first 8 lines of the WHOLE file for the date line
     (never lines[:header_idx]) - correct regardless of whether the
     title block lands before or after the header.
  2. Drop any row with no Symbol or no ISIN (blank-after-strip, not
     just NaN) BEFORE the market/currency filter - discards the
     title-line-turned-data-rows generically, by content.
  3. fetch_oseax()'s own warning log line now names every FAILING
     check and its own detail (row_count/canary/freshness/parse) -
     the live failure only ever logged the generic "failed health
     check(s)", giving no way to tell which check(s) failed from the
     log alone.

Covers (matching the task's own enumerated test list):
  PART 1: the REAL (header-first) layout passes every check - row
          count, canary, freshness - and the date line is captured
          correctly.
  PART 2: the OLD (title-first) layout TASK 93a's own fixture used
          still parses correctly too (kept as a second fixture, per
          the task's own "keep a title-first fixture too").
  PART 3: no date line at all (on the real header-first shape) ->
          freshness check FAILS, never silently passes.
  PART 4: a date line >5 weekdays old (on the real header-first
          shape) -> freshness check fails.
  PART 5: a row with a Symbol but a BLANK ISIN is dropped before the
          market/currency filter (not just a wholly-blank row).
  PART 6: fetch_oseax()'s own warning line names the failing check(s)
          and their own detail, not just the generic reason string.

Full suite, plus tests/test_director_task93_oslo_all_share.py and
tests/test_director_task93a_oseax_real_format.py, must still pass.

Run: python3 tests/test_director_task93b_oseax_date_line_fix.py
"""
import datetime
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Computed from "today" rather than hard-coded, so a "fresh" date line
# never bit-rots into an accidentally-stale one as real time passes.
_TODAY_DATE_LINE = datetime.datetime.now(datetime.timezone.utc).strftime("%d %b %Y")

TESTVOL = tempfile.mkdtemp(prefix="task93b_test_")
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


def _real_live_shaped_csv(n_filler_rows=150, date_line=None,
                           include_cadeler_dup=True, include_blank_isin_row=False):
    """The REAL live Euronext XOSL shape, verified 5 Dec 2026: HEADER
    FIRST ("Name;ISIN;Symbol;Market;Currency;Turnover" - note the
    column order, Name/ISIN/Symbol, is the Director's own literal
    quote, not TASK 93a's old Symbol-first guess), THEN the title
    block (3 lines), THEN the data rows."""
    lines = [
        "Name;ISIN;Symbol;Market;Currency;Turnover",
        "European Equities",
        date_line or _TODAY_DATE_LINE,
        "All datapoints provided as of end of last active trading day.",
    ]
    for t in _CANARIES:
        lines.append(f"{t} Company;NO001000000{t[0]};{t};Oslo Børs;NOK;1000000")
    for i in range(n_filler_rows):
        lines.append(f"Filler Company {i};NO00200{i:05d};FILL{i:04d};Oslo Børs;NOK;{100000 + i}")
    if include_cadeler_dup:
        lines.append("Cadeler A;DK0061414711;CADELER;Oslo Børs;NOK;50000")
        lines.append("Cadeler B (real);DK0061414711;CADELER;Oslo Børs;NOK;9999999")
    if include_blank_isin_row:
        # A row with a real Symbol but a BLANK ISIN - must still be
        # dropped by the Symbol/ISIN filter (item 2 of the fix),
        # independent of whether Symbol alone looks blank.
        lines.append("Ghost Row;;GHOST;Oslo Børs;NOK;123456")
    return "\n".join(lines)


def _title_first_shaped_csv(n_filler_rows=150, date_line=None):
    """TASK 93a's own ORIGINAL fixture shape - title block BEFORE the
    header. Kept as a second, separate fixture (the task's own "keep
    a title-first fixture too") to prove the date-line search still
    works correctly regardless of which side of the header it lands
    on."""
    lines = [
        "European Equities",
        date_line or _TODAY_DATE_LINE,
        "All datapoints provided as of end of last active trading day",
        "Symbol;ISIN;Name;Market;Currency;Turnover",
    ]
    for t in _CANARIES:
        lines.append(f"{t};NO001000000{t[0]};{t} Company;Oslo Børs;NOK;1000000")
    for i in range(n_filler_rows):
        lines.append(f"FILL{i:04d};NO00200{i:05d};Filler Company {i};Oslo Børs;NOK;{100000 + i}")
    return "\n".join(lines)


# ======================================================================
# PART 1: the REAL (header-first) layout - date line captured, every
# health check passes.
# ======================================================================
print("PART 1: real live (header-first) layout")

_today = datetime.datetime.now(datetime.timezone.utc)
_real_csv = _real_live_shaped_csv()
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp(_real_csv)
    df_real, file_date_real = se._fetch_oseax_raw()
check("1a: the real header-first shape parses, never None/empty",
      df_real is not None and not df_real.empty)
check("1b: the date line is found even though it's AFTER the header "
      "(header_idx=0, so lines[:header_idx] would always be empty - the exact bug)",
      file_date_real is not None and file_date_real.year == _today.year
      and file_date_real.month == _today.month and file_date_real.day == _today.day)
check("1c: CADELER appears exactly once after de-duplication (higher Turnover kept)",
      len(df_real[df_real["Ticker"] == "CADELER.OL"]) == 1)

_checks_real = se._check_oseax(df_real, file_date_real)
check("1d: row_count check passes", _checks_real["row_count"]["ok"] is True)
check("1e: canary check passes (all 5 present)", _checks_real["canary"]["ok"] is True)
check("1f: freshness check passes (a fresh date line, correctly found)",
      _checks_real["freshness"]["ok"] is True)
check("1g: every check passes on the real live shape (the exact scenario that failed live)",
      all(c["ok"] for c in _checks_real.values()))

# ======================================================================
# PART 2: the OLD title-first fixture shape still parses correctly too.
# ======================================================================
print("PART 2: title-first (TASK 93a's own old shape) still works")

_title_first_csv = _title_first_shaped_csv()
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp(_title_first_csv)
    df_tf, file_date_tf = se._fetch_oseax_raw()
check("2a: title-first shape still parses correctly", df_tf is not None and not df_tf.empty)
check("2b: title-first shape's date line is still found correctly",
      file_date_tf is not None and file_date_tf.year == _today.year
      and file_date_tf.month == _today.month and file_date_tf.day == _today.day)
_checks_tf = se._check_oseax(df_tf, file_date_tf)
check("2c: every check still passes on the title-first shape (no regression)",
      all(c["ok"] for c in _checks_tf.values()))

# ======================================================================
# PART 3: no date line at all (real header-first shape) -> freshness FAILS.
# ======================================================================
print("PART 3: no date line at all -> freshness check fails")

_no_date_lines = [
    "Name;ISIN;Symbol;Market;Currency;Turnover",
    "European Equities", "no date here at all",
    "All datapoints provided as of end of last active trading day.",
]
for t in _CANARIES:
    _no_date_lines.append(f"{t} Company;NO001000000{t[0]};{t};Oslo Børs;NOK;1000000")
for i in range(150):
    _no_date_lines.append(f"Filler Company {i};NO00200{i:05d};FILL{i:04d};Oslo Børs;NOK;{100000 + i}")
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp("\n".join(_no_date_lines))
    df_nodate, date_nodate = se._fetch_oseax_raw()
_checks_nodate = se._check_oseax(df_nodate, date_nodate)
check("3a: no date line anywhere in the first 8 lines -> file_date is None",
      date_nodate is None)
check("3b: freshness check FAILS when there's no date line (never silently passes)",
      _checks_nodate["freshness"]["ok"] is False)
check("3c: the rest of the file still parses fine (date line is the only thing missing)",
      df_nodate is not None and not df_nodate.empty)

# ======================================================================
# PART 4: a stale date (>5 weekdays old, real header-first shape).
# ======================================================================
print("PART 4: stale date line (>5 weekdays old) -> freshness check fails")

_stale_csv = _real_live_shaped_csv(date_line="01 Jan 2020")
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp(_stale_csv)
    df_stale, date_stale = se._fetch_oseax_raw()
_checks_stale = se._check_oseax(df_stale, date_stale)
check("4a: the stale date line is still correctly captured (01 Jan 2020)",
      date_stale is not None and date_stale.year == 2020)
check("4b: freshness check FAILS for a stale date on the real header-first shape",
      _checks_stale["freshness"]["ok"] is False)

# ======================================================================
# PART 5: a row with a real Symbol but a BLANK ISIN is dropped.
# ======================================================================
print("PART 5: Symbol/ISIN blank-row filtering")

_blank_isin_csv = _real_live_shaped_csv(include_blank_isin_row=True)
with mock.patch.object(se, "requests") as _mock_requests:
    _mock_requests.get.return_value = _FakeResp(_blank_isin_csv)
    df_blank, _ = se._fetch_oseax_raw()
check("5a: a row with Symbol='GHOST' but a BLANK ISIN is dropped (not just a wholly-blank row)",
      "GHOST.OL" not in set(df_blank["Ticker"]))
check("5b: every OTHER row is unaffected by that filter",
      len(df_blank) == len(df_real))

# ======================================================================
# PART 6: fetch_oseax()'s own warning line names the failing check(s).
# ======================================================================
print("PART 6: warning log line names failing checks + details")

import io as _io
import logging

_log_buf = _io.StringIO()
_handler = logging.StreamHandler(_log_buf)
se._log.addHandler(_handler)
se._log.setLevel(logging.WARNING)
try:
    with mock.patch.object(se, "requests") as _mock_requests:
        _mock_requests.get.return_value = _FakeResp(_stale_csv)
        se.fetch_oseax.clear()
        se.fetch_oseax()
finally:
    se._log.removeHandler(_handler)
_warning_text = _log_buf.getvalue()
check("6a: the warning line is present", "failed health check" in _warning_text)
check("6b: the warning line names the FAILING check by name ('freshness')",
      "freshness" in _warning_text)
check("6c: the warning line includes that check's own detail (the stale date/age)",
      "2020-01-01" in _warning_text)
check("6d: the warning line does NOT claim row_count/canary failed (they passed)",
      "row_count:" not in _warning_text and "canary:" not in _warning_text)

print()
print(f"PASS={passed} FAIL={failed}")
if failed:
    sys.exit(1)
