"""
TASK 92b (Director-directed, 4 Dec 2026) - ONE diagnostic log line for
Earnings Trends EPS. Extended by TASK 94 (4 Dec 2026) - see that task's
own test file (test_director_task94_eps_resolver.py) for full coverage
of the new fields' VALUES; this file covers the line's own mechanics
(once per ticker, never breaks the page) against the new bundle-taking
signature.

PROBLEM: Earnings Trends shows only the TTM EPS bar for every company
(TASK 92). This sandbox cannot reach Yahoo to confirm why live, so we need
the answer from a real production page load instead.

FIX (no behaviour change anywhere - no change to _eps_series()/_eps_ttm(),
_ROW_ALIASES, caching, or source selection): fundamentals_data._log_eps_diag()
is a new function, called ONCE per ticker per process, right after
get_bundle()'s own bundle is finished being built (after the source -
yfinance or EODHD - is chosen, right before _write_cache()/return). It
prints one "[eps_diag] ..." line with: ticker, source, statement_years,
the live yfinance.__version__, the annual income statement's own column
dates, whether "Basic EPS"/"Diluted EPS" is present, how many non-null
values the (preferred Basic, else Diluted) EPS row carries, whether a
Net Income row is present, the total row count, and (TASK 94) whether
Diluted/Basic Average Shares is present, the resolver's own annual/
quarterly method, and the share-class/ADR guard's verdict. (TASK 94c,
4 Dec 2026) also whether the balance sheet carries an "Ordinary Shares
Number" row (has_ord_shares_annual/has_ord_shares_q - the new tier-3
resolver's own input). The call site wraps it in its own try/except so
a diagnostic failure can never break a page.

TASK 94 signature change: _log_eps_diag(ticker, income, source,
statement_years) -> _log_eps_diag(ticker, bundle) - it now reaches into
auto_compounder_engine's resolver/guard (local import, since auto_
compounder_engine imports fundamentals_data) and needs income_q/info
too, which only the whole bundle carries.

TASK 94b-diag's own real-network raw-payload diagnostic (_log_eps_raw_
diag(), two direct Yahoo fundamentals-timeseries GETs this function
briefly also called) is REMOVED by TASK 94c (4 Dec 2026, diagnostic
done - root cause confirmed live) - none of this file's own fixtures
ever exercised it (no mocking of it was ever needed here), so nothing
in this file changes as a result.

Covers:
  PART 1: _log_eps_diag() field correctness on a yfinance-shaped fixture
          (Basic EPS + Diluted EPS + Net Income present, one EPS value
          null) - printed exactly once, every TASK 92b field right.
  PART 2: _log_eps_diag() on an EODHD-shaped fixture (no EPS row at all,
          same as _eps_series()'s own documented "EODHD carries no EPS
          row" case) - has_basic_eps/has_diluted_eps False, eps_nonnull
          0, has_net_income True.
  PART 3: an empty/missing bundle (income/income_q/info all missing)
          never raises - every field degrades to its empty-case default.
  PART 4: integration - get_bundle() calls _log_eps_diag() exactly once
          per ticker with the real, final (post-EODHD-override) bundle.
  PART 5: an exception INSIDE _log_eps_diag() (forced) is caught by the
          call site's own try/except - get_bundle() still returns a
          complete, valid bundle, byte-identical to the no-exception
          case apart from this diagnostic itself never having printed.

Full suite, 0 failures required alongside this file.

Run: python3 tests/test_director_task92b_eps_diag_log.py
"""
import contextlib
import io
import os
import re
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
import yfinance as yf

import fundamentals_data as fd


def _parse_eps_diag_line(line):
    """Pulls every 'key=value' token out of one '[eps_diag] ...' line -
    tolerant of spaces inside a bracketed list value like annual_cols=[...]."""
    assert line.startswith("[eps_diag] ")
    body = line[len("[eps_diag] "):]
    ticker, rest = body.split(" ", 1)
    out = {"ticker": ticker}
    # annual_cols=[...] may itself contain commas/spaces - isolate it first.
    m = re.search(r"annual_cols=(\[[^\]]*\])", rest)
    out["annual_cols"] = m.group(1) if m else None
    rest_wo_cols = re.sub(r"annual_cols=\[[^\]]*\]", "annual_cols=__SKIP__", rest)
    for tok in rest_wo_cols.split(" "):
        if "=" in tok:
            k, v = tok.split("=", 1)
            if k != "annual_cols":
                out[k] = v
    return out


def _bundle(income=None, income_q=None, info=None, source="yfinance", statement_years=0):
    return {
        "income": income, "income_q": income_q, "info": info or {},
        "meta": {"source": source, "statement_years": statement_years},
    }


# ======================================================================
# PART 1: yfinance-shaped fixture.
# ======================================================================
print("PART 1: yfinance-shaped fixture")

_yf_income = pd.DataFrame(
    {
        pd.Timestamp("2026-06-30"): [100.0, 2.5, 2.4, 1000.0],
        pd.Timestamp("2025-06-30"): [90.0, None, 2.1, 900.0],
        pd.Timestamp("2024-06-30"): [80.0, 1.8, 1.7, 800.0],
    },
    index=["Net Income", "Basic EPS", "Diluted EPS", "Total Revenue"],
)

_buf = io.StringIO()
with contextlib.redirect_stdout(_buf):
    fd._log_eps_diag("CASH", _bundle(income=_yf_income, source="yfinance", statement_years=3))
_out = _buf.getvalue()
_lines = [l for l in _out.splitlines() if l.startswith("[eps_diag]")]
check("1a: exactly one [eps_diag] line printed", len(_lines) == 1)
_fields = _parse_eps_diag_line(_lines[0])
check("1b: ticker is CASH", _fields["ticker"] == "CASH")
check("1c: source=yfinance", _fields["source"] == "yfinance")
check("1d: statement_years=3", _fields["statement_years"] == "3")
check("1e: yfinance version matches the installed library",
      _fields["yfinance"] == getattr(yf, "__version__", "unknown"))
check("1f: annual_cols carries all 3 column dates",
      _fields["annual_cols"] == "['2026-06-30', '2025-06-30', '2024-06-30']")
check("1g: has_basic_eps=True", _fields["has_basic_eps"] == "True")
check("1h: has_diluted_eps=True", _fields["has_diluted_eps"] == "True")
check("1i: eps_nonnull=2 (Basic EPS has one null value out of 3)", _fields["eps_nonnull"] == "2")
check("1j: has_net_income=True", _fields["has_net_income"] == "True")
check("1k: n_income_rows=4", _fields["n_income_rows"] == "4")
check("1l: eps_method=reported (the row is present at the latest column)",
      _fields["eps_method"] == "reported")
check("1m: basis_check=skipped (no trailingEps in this fixture's info)",
      _fields["basis_check"] == "skipped")
check("1n: has_ord_shares_annual=False (this _bundle() helper carries no 'balance' key at all)",
      _fields["has_ord_shares_annual"] == "False")
check("1o: has_ord_shares_q=False (no quarterly balance sheet is fetched anywhere in this codebase)",
      _fields["has_ord_shares_q"] == "False")

# ======================================================================
# PART 2: EODHD-shaped fixture - no EPS row at all (same case
# auto_compounder_engine._eps_series() already documents: "EODHD's
# statements carry no EPS row at all").
# ======================================================================
print("PART 2: EODHD-shaped fixture (no EPS row)")

_eodhd_income = pd.DataFrame(
    {
        "2026-12-31": [500.0, 5000.0],
        "2025-12-31": [450.0, 4500.0],
    },
    index=["Net Income", "Total Revenue"],
)

_buf2 = io.StringIO()
with contextlib.redirect_stdout(_buf2):
    fd._log_eps_diag("WMS", _bundle(income=_eodhd_income, source="eodhd", statement_years=2))
_lines2 = [l for l in _buf2.getvalue().splitlines() if l.startswith("[eps_diag]")]
check("2a: exactly one [eps_diag] line printed", len(_lines2) == 1)
_fields2 = _parse_eps_diag_line(_lines2[0])
check("2b: source=eodhd", _fields2["source"] == "eodhd")
check("2c: has_basic_eps=False (no EPS row at all)", _fields2["has_basic_eps"] == "False")
check("2d: has_diluted_eps=False", _fields2["has_diluted_eps"] == "False")
check("2e: eps_nonnull=0 when the EPS row is absent entirely", _fields2["eps_nonnull"] == "0")
check("2f: has_net_income=True", _fields2["has_net_income"] == "True")
check("2g: n_income_rows=2", _fields2["n_income_rows"] == "2")
check("2h: has_diluted_avg_shares=False (no avg-shares row either)",
      _fields2["has_diluted_avg_shares"] == "False")
check("2i: eps_method=none (no EPS row, no avg shares, no current shares in info)",
      _fields2["eps_method"] == "none")

# ======================================================================
# PART 3: empty/missing bundle fields never raise.
# ======================================================================
print("PART 3: empty/missing bundle fields never raise")

for _label, _income in [("empty DataFrame", pd.DataFrame()), ("None", None)]:
    _buf3 = io.StringIO()
    try:
        with contextlib.redirect_stdout(_buf3):
            fd._log_eps_diag("EMPTYX", _bundle(income=_income, source="yfinance", statement_years=0))
        _raised = False
    except Exception:
        _raised = True
    check(f"3: {_label} -> never raises", not _raised)
    _lines3 = [l for l in _buf3.getvalue().splitlines() if l.startswith("[eps_diag]")]
    if _lines3:
        _f3 = _parse_eps_diag_line(_lines3[0])
        check(f"3: {_label} -> has_basic_eps=False", _f3.get("has_basic_eps") == "False")
        check(f"3: {_label} -> eps_nonnull=0", _f3.get("eps_nonnull") == "0")
        check(f"3: {_label} -> n_income_rows=0", _f3.get("n_income_rows") == "0")
        check(f"3: {_label} -> eps_method=none", _f3.get("eps_method") == "none")
        check(f"3: {_label} -> q_eps_method=none", _f3.get("q_eps_method") == "none")
        check(f"3: {_label} -> basis_check=skipped", _f3.get("basis_check") == "skipped")

# ======================================================================
# PART 4 & 5: get_bundle() integration - exactly one call, right
# arguments, and an exception inside it never affects the returned
# bundle.
# ======================================================================
print("PART 4/5: get_bundle() integration")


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


def _run_get_bundle(log_eps_diag_side_effect=None):
    with mock.patch.object(fd, "yf", _FakeYF()), \
         mock.patch.object(fd, "_fetch_yfinance_statements",
                            return_value=(_yf_income, pd.DataFrame(), pd.DataFrame())), \
         mock.patch.object(fd, "_overlay_fresh_price", side_effect=lambda info, tk, income=None: info), \
         mock.patch.object(fd, "_fetch_yfinance_quarterly_income", return_value=pd.DataFrame()), \
         mock.patch.object(fd, "_fetch_yfinance_quarterly_cashflow", return_value=pd.DataFrame()), \
         mock.patch.object(fd, "_write_cache"), \
         mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop("EODHD_API_KEY", None)
        _diag_calls = []
        _real_log_eps_diag = fd._log_eps_diag

        def _tracking_log_eps_diag(*a, **kw):
            _diag_calls.append((a, kw))
            if log_eps_diag_side_effect is not None:
                raise log_eps_diag_side_effect
            return _real_log_eps_diag(*a, **kw)

        with mock.patch.object(fd, "_log_eps_diag", side_effect=_tracking_log_eps_diag):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                bundle = fd.get_bundle("CASH", force_refresh=True)
            return bundle, _diag_calls, buf.getvalue()


_bundle4, _calls4, _out4 = _run_get_bundle()
check("4a: get_bundle() returns a non-None bundle", _bundle4 is not None)
check("4b: _log_eps_diag called exactly once", len(_calls4) == 1)
check("4c: called with the ticker, then the real bundle object itself",
      _calls4[0][0][0] == "CASH" and _calls4[0][0][1] is _bundle4)
check("4d: the bundle passed carries source='yfinance' in its own meta",
      _calls4[0][0][1]["meta"]["source"] == "yfinance")
check("4e: the bundle's own income is the real final (post-EODHD-override) DataFrame",
      _calls4[0][0][1]["income"] is _bundle4["income"])
check("4f: the [eps_diag] line actually printed in a real get_bundle() run",
      "[eps_diag] CASH" in _out4)

_bundle5, _calls5, _out5 = _run_get_bundle(log_eps_diag_side_effect=RuntimeError("forced eps_diag failure"))
check("5a: get_bundle() still returns a non-None bundle despite the forced exception",
      _bundle5 is not None)
check("5b: _log_eps_diag was still attempted exactly once", len(_calls5) == 1)
check("5c: the bundle's shape/content is unaffected - same income DataFrame",
      _bundle5["income"] is _yf_income)
check("5d: the bundle's meta/source is unaffected",
      _bundle5["meta"]["source"] == "yfinance" and _bundle5["meta"]["statement_years"] == _bundle4["meta"]["statement_years"])
check("5e: no [eps_diag] line made it out (the forced exception fired before print)",
      "[eps_diag]" not in _out5)

# ======================================================================
print(f"\n{passed} passed, {failed} failed")
if failed:
    sys.exit(1)
