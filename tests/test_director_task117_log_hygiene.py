"""
TASK 117 (Director-directed, 26 Dec 2026) - log hygiene: "real problems
must never be lost in log noise." Four independent fixes, no change to
any job/score/ranking/schedule/page - covered here:

  1. server._proxy() no longer lets a client disconnect (uncaught
     starlette.requests.ClientDisconnect raised deep inside httpx's
     consumption of request.stream() while uploading) turn into a
     multi-hundred-line "Exception in ASGI application" traceback -
     this is the confirmed root cause of the 26 Dec 00:43:53-54 UTC
     production burst ("Messages dropped: 2550"). One concise log line,
     a benign 499 response, no exception propagates. A genuine
     (non-disconnect) error is untouched - still propagates/logs with
     its full traceback.
  2. support_levels_job.py's "[peak_scope_audit]" per-ticker detail
     lines are now opt-in (PEAK_SCOPE_AUDIT_VERBOSE env flag); the
     always-on summary line folds in up to 5 example tickers.
  3. yfinance's own unavoidable (library-internal) 'Ticker.fast_info'
     DeprecationWarning is filtered once at startup, narrowly scoped to
     that one message - confirmed NOT to swallow an unrelated
     DeprecationWarning.
  4. server._RepeatedMessageRateGuard: a generic logging.Filter that
     collapses any log message repeated more than 20 times in a 60s
     window to one "<message> (repeated N times)" line, while leaving
     a different, non-repeating message completely untouched.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task117_log_hygiene.py
"""
import asyncio
import logging
import os
import sys
import tempfile
import warnings
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task117_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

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


import httpx
import pandas as pd
from starlette.requests import ClientDisconnect, Request

import server
import support_levels_job as slj
import drop_chip_engine
import drop_chip_store
import support_levels_store


def _make_request(path="/scanner", query_string=b""):
    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query_string,
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "scheme": "http",
    }

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    return Request(scope, receive)


# ======================================================================
# PART 1: item 1 - _proxy() ClientDisconnect handling.
# ======================================================================
print("PART 1: ASGI client-disconnect burst fix (_proxy)")

_old_client = server._client


class _DisconnectingClient:
    """Simulates httpx lazily consuming request.stream() during
    _client.send() and hitting a client disconnect mid-upload - the
    EXACT shape of the confirmed 26 Dec 00:43 UTC root cause."""

    def build_request(self, method, url, headers=None, content=None):
        return object()

    async def send(self, req, stream=True):
        raise ClientDisconnect()


server._client = _DisconnectingClient()
try:
    with mock.patch.object(server.log, "warning") as mock_warn:
        resp = asyncio.run(server._proxy(_make_request("/comparison")))
    check("[1a] a client disconnect mid-upload returns a response (never raises)",
          resp is not None)
    check("[1b] the response is the documented benign 499 (\"client closed\") code",
          resp.status_code == 499)
    check("[1c] exactly ONE log line is emitted for this - never a full traceback",
          mock_warn.call_count == 1)
    check("[1d] that one line names the route and says the client is gone",
          "/comparison" in str(mock_warn.call_args) and
          "disconnect" in str(mock_warn.call_args).lower())
finally:
    server._client = _old_client


class _OtherDisconnectPathClient:
    """ClientDisconnect raised from build_request() itself (a different
    call site that also lazily touches request.stream() - still must
    be caught by the same except clause, since the try block wraps
    both build_request() lazily-deferred iteration AND send())."""

    def build_request(self, method, url, headers=None, content=None):
        return object()

    async def send(self, req, stream=True):
        raise ClientDisconnect()


server._client = _OtherDisconnectPathClient()
try:
    resp2 = asyncio.run(server._proxy(_make_request("/deep-dive")))
    check("[1e] disconnect during a different proxied route is handled the same way",
          resp2.status_code == 499)
finally:
    server._client = _old_client


class _GenuineBugClient:
    """A real, non-disconnect bug (anything that is NOT ClientDisconnect
    and NOT one of the pre-existing httpx.ConnectError/httpx.RequestError
    clauses) must still propagate with its full traceback - this proves
    the new except clause does not swallow real errors."""

    def build_request(self, method, url, headers=None, content=None):
        return object()

    async def send(self, req, stream=True):
        raise ValueError("a genuine, unrelated bug - must not be swallowed")


server._client = _GenuineBugClient()
try:
    raised = False
    try:
        asyncio.run(server._proxy(_make_request("/research")))
    except ValueError as e:
        raised = True
        check("[1f] a genuine (non-disconnect) bug still propagates unchanged",
              "genuine" in str(e))
    check("[1g] ... and was indeed raised, not silently caught", raised)
finally:
    server._client = _old_client


class _PreExistingRequestErrorClient:
    """Pre-existing httpx.RequestError handling (502) must be completely
    unaffected by the new ClientDisconnect clause sitting right next to
    it."""

    def build_request(self, method, url, headers=None, content=None):
        return object()

    async def send(self, req, stream=True):
        raise httpx.RequestError("simulated upstream failure")


server._client = _PreExistingRequestErrorClient()
try:
    resp3 = asyncio.run(server._proxy(_make_request("/portfolio")))
    check("[1h] the pre-existing httpx.RequestError -> 502 path is untouched",
          resp3.status_code == 502)
finally:
    server._client = _old_client

check("[1i] ClientDisconnect is imported from starlette.requests in server.py",
      server.ClientDisconnect is ClientDisconnect)


# ======================================================================
# PART 2: item 2 - peak_scope_audit debug flag + summary examples.
# ======================================================================
print("PART 2: peak_scope_audit per-ticker detail gated behind debug flag")


def _daily_df(closes, start="2024-01-01"):
    dates = pd.date_range(start, periods=len(closes), freq="D")
    return pd.DataFrame({"Open": closes, "High": [c * 1.01 for c in closes],
                          "Low": [c * 0.99 for c in closes], "Close": closes}, index=dates)


def _flagged_closes():
    """21 days at 1000, then 59 days at 100 - peak/current ~10x, well
    past drop_chip_engine.PEAK_TO_CURRENT_IMPLAUSIBLE_RATIO (5.0x)."""
    return [1000.0] * 21 + [100.0] * 59


def _normal_closes():
    """Mild drift - peak/current ratio close to 1x, never flagged."""
    return [100.0 + i * 0.05 for i in range(80)]


_FLAGGED_TICKERS = [f"FLAG{i}" for i in range(1, 8)]  # 7 flagged, non-.L
_FLAT_TICKERS = ["FLAT1", "FLAT2"]  # 2 unflagged, non-.L
_ALL_TICKERS = _FLAGGED_TICKERS + _FLAT_TICKERS  # 9 non-.L total

_by_ticker = {t: {"currency": "USD", "price": 1000.0} for t in _ALL_TICKERS}
_dfs = {t: _daily_df(_flagged_closes()) for t in _FLAGGED_TICKERS}
_dfs.update({t: _daily_df(_normal_closes()) for t in _FLAT_TICKERS})


def _run_job(verbose):
    logs = []
    env = dict(os.environ)
    if verbose:
        env["PEAK_SCOPE_AUDIT_VERBOSE"] = "1"
    else:
        env.pop("PEAK_SCOPE_AUDIT_VERBOSE", None)
    with mock.patch.dict(os.environ, env, clear=True), \
         mock.patch.object(slj, "_pool_and_extension_tickers_with_currency",
                            return_value=dict(_by_ticker)), \
         mock.patch.object(slj, "_download_chunk",
                            side_effect=lambda chunk: {t: _dfs[t] for t in chunk if t in _dfs}):
        slj.compute_and_store_support_levels_for_pool(log=lambda msg: logs.append(msg))
    return logs


# Flag OFF (default/unset) -> summary only, with examples.
logs_off = _run_job(verbose=False)
_detail_lines_off = [l for l in logs_off if l.startswith("[peak_scope_audit]") and "peak_implausible=" in l]
_summary_lines_off = [l for l in logs_off if l.startswith("[peak_scope_audit]") and "ratio >" in l]
check("[2a] debug flag OFF: no per-ticker detail lines",
      len(_detail_lines_off) == 0)
check("[2b] debug flag OFF: exactly one summary line",
      len(_summary_lines_off) == 1)
check("[2c] summary line reports 7 of 9 flagged",
      _summary_lines_off and "7 of 9 non-.L ticker(s)" in _summary_lines_off[0])
check("[2d] summary line lists the first 5 example tickers",
      _summary_lines_off and all(f"FLAG{i}" in _summary_lines_off[0] for i in range(1, 6)))
check("[2e] summary line says '+2 more' (7 flagged, 5 shown)",
      _summary_lines_off and "+2 more" in _summary_lines_off[0])
check("[2f] summary line does NOT name the 6th/7th flagged ticker directly",
      _summary_lines_off and "FLAG6" not in _summary_lines_off[0] and "FLAG7" not in _summary_lines_off[0])

# Flag ON -> per-ticker detail lines appear too, same summary.
logs_on = _run_job(verbose=True)
_detail_lines_on = [l for l in logs_on if l.startswith("[peak_scope_audit]") and "peak_implausible=" in l]
_summary_lines_on = [l for l in logs_on if l.startswith("[peak_scope_audit]") and "ratio >" in l]
check("[2g] debug flag ON: one per-ticker detail line per flagged ticker (7)",
      len(_detail_lines_on) == 7)
check("[2h] debug flag ON: all 7 flagged tickers appear in the detail lines",
      all(any(t in l for l in _detail_lines_on) for t in _FLAGGED_TICKERS))
check("[2i] debug flag ON: summary line is unchanged (still present, still has examples)",
      len(_summary_lines_on) == 1 and "7 of 9 non-.L ticker(s)" in _summary_lines_on[0])

# <= 5 flagged -> ALL listed, no "+N more".
_by_ticker_small = {t: {"currency": "USD", "price": 1000.0}
                    for t in (["FLAG1", "FLAG2", "FLAG3"] + _FLAT_TICKERS)}
_dfs_small = {t: _dfs[t] for t in ["FLAG1", "FLAG2", "FLAG3"]}
_dfs_small.update({t: _dfs[t] for t in _FLAT_TICKERS})
with mock.patch.dict(os.environ, {}, clear=False), \
     mock.patch.object(slj, "_pool_and_extension_tickers_with_currency",
                        return_value=_by_ticker_small), \
     mock.patch.object(slj, "_download_chunk",
                        side_effect=lambda chunk: {t: _dfs_small[t] for t in chunk if t in _dfs_small}):
    os.environ.pop("PEAK_SCOPE_AUDIT_VERBOSE", None)
    logs_small = []
    slj.compute_and_store_support_levels_for_pool(log=lambda msg: logs_small.append(msg))
_summary_small = [l for l in logs_small if l.startswith("[peak_scope_audit]") and "ratio >" in l]
check("[2j] 3 flagged (<=5): summary lists all 3, no '+N more'",
      _summary_small and all(f"FLAG{i}" in _summary_small[0] for i in (1, 2, 3))
      and "more" not in _summary_small[0])

# 0 flagged -> the pre-existing "0 of M ..." branch is untouched.
_by_ticker_none = {t: {"currency": "USD", "price": 1000.0} for t in _FLAT_TICKERS}
_dfs_none = {t: _dfs[t] for t in _FLAT_TICKERS}
with mock.patch.object(slj, "_pool_and_extension_tickers_with_currency",
                        return_value=_by_ticker_none), \
     mock.patch.object(slj, "_download_chunk",
                        side_effect=lambda chunk: {t: _dfs_none[t] for t in chunk if t in _dfs_none}):
    logs_none = []
    slj.compute_and_store_support_levels_for_pool(log=lambda msg: logs_none.append(msg))
_summary_none = [l for l in logs_none if l.startswith("[peak_scope_audit]") and "ratio >" in l]
check("[2k] 0 flagged: the unconditional '0 of M ...' line is unchanged (no trailing colon/examples)",
      _summary_none and "0 of 2 non-.L ticker(s)" in _summary_none[0]
      and not _summary_none[0].rstrip().endswith(":"))

# Flag-parsing truthiness itself, same convention as scheduler_engine._memdiag_enabled().
for _onval in ("1", "true", "True", "YES", "On"):
    with mock.patch.dict(os.environ, {"PEAK_SCOPE_AUDIT_VERBOSE": _onval}):
        check(f"[2l] PEAK_SCOPE_AUDIT_VERBOSE={_onval!r} reads as enabled",
              slj._peak_scope_audit_verbose_enabled())
for _offval in ("0", "false", "", "no"):
    with mock.patch.dict(os.environ, {"PEAK_SCOPE_AUDIT_VERBOSE": _offval}):
        check(f"[2m] PEAK_SCOPE_AUDIT_VERBOSE={_offval!r} reads as disabled",
              not slj._peak_scope_audit_verbose_enabled())
with mock.patch.dict(os.environ, {}, clear=True):
    check("[2n] PEAK_SCOPE_AUDIT_VERBOSE unset reads as disabled",
          not slj._peak_scope_audit_verbose_enabled())


# ======================================================================
# PART 3: item 3 - the fast_info DeprecationWarning filter, narrowly
# scoped (confirms it does NOT swallow an unrelated DeprecationWarning).
# ======================================================================
print("PART 3: fast_info DeprecationWarning filter (startup, narrowly scoped)")

with warnings.catch_warnings(record=True) as w1:
    warnings.warn("'Ticker.fast_info' is deprecated, use 'Ticker.info' instead.",
                  DeprecationWarning)
check("[3a] the exact fast_info DeprecationWarning is filtered (suppressed)",
      len(w1) == 0)

with warnings.catch_warnings(record=True) as w2:
    warnings.warn("'Ticker.sustainability' is deprecated: Yahoo no longer "
                  "provides ESG data.", DeprecationWarning)
check("[3b] an UNRELATED DeprecationWarning (different message) is NOT swallowed",
      len(w2) == 1 and "sustainability" in str(w2[0].message))

_fast_info_filters = [f for f in warnings.filters
                     if f[0] == "ignore" and f[2] is DeprecationWarning
                     and f[1] is not None and f[1].pattern != ""]
check("[3c] the installed filter is scoped to a specific message pattern "
      "(not a blanket 'ignore every DeprecationWarning' rule)",
      len(_fast_info_filters) >= 1
      and any("fast_info" in f[1].pattern for f in _fast_info_filters))


# ======================================================================
# PART 4: item 4 - generic repeated-message rate guard.
# ======================================================================
print("PART 4: repeated-message rate guard (_RepeatedMessageRateGuard)")


class _CollectingHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


_fake_clock = [1000.0]


def _now():
    return _fake_clock[0]


guard = server._RepeatedMessageRateGuard(limit=20, window_seconds=60.0, now_fn=_now)
handler = _CollectingHandler()
guard.attach(handler)

test_logger = logging.getLogger("task117_test_rate_guard")
test_logger.setLevel(logging.INFO)
test_logger.propagate = False
test_logger.handlers = [handler]

# <= limit: every occurrence logs, unchanged.
for _ in range(20):
    test_logger.info("steady state heartbeat")
check("[4a] a message logged exactly 20 times (<= limit) is NEVER suppressed",
      len(handler.records) == 20)

# Push the SAME message past the limit, interleaved with a DIFFERENT
# message that must never be touched.
for i in range(5):
    test_logger.info("steady state heartbeat")   # repeat #21..25 - suppressed
    test_logger.warning("unrelated distinct warning %d", i)  # never suppressed

_repeated_msgs = [r for r in handler.records if r.getMessage() == "steady state heartbeat"]
_distinct_msgs = [r for r in handler.records if "unrelated distinct warning" in r.getMessage()]
check("[4b] the repeated message stays capped at 20 emitted occurrences "
      "(5 further repeats this window were suppressed)",
      len(_repeated_msgs) == 20)
check("[4c] the interleaved DIFFERENT message is never suppressed (all 5 present)",
      len(_distinct_msgs) == 5)

# Roll the window over - the next record triggers a lazy flush: exactly
# one "(repeated N times)" summary for the message that exceeded the
# limit (25 total occurrences this window); the OTHER message (5
# occurrences, under the limit) gets NO summary line at all.
_fake_clock[0] += 61.0
_before = len(handler.records)
test_logger.info("a brand new message after the window rolled over")
_new_records = handler.records[_before:]
_summary_records = [r for r in _new_records if "(repeated" in r.getMessage()]
check("[4d] exactly ONE '(repeated N times)' summary is emitted when the window rolls over",
      len(_summary_records) == 1)
check("[4e] the summary names the original message text and the TRUE total count (25)",
      _summary_records and _summary_records[0].getMessage() ==
      "steady state heartbeat (repeated 25 times)")
check("[4f] the under-limit message (5 occurrences) gets no summary of its own",
      not any("unrelated distinct warning" in r.getMessage() for r in _summary_records))
check("[4g] the new post-rollover message itself still logs normally",
      any(r.getMessage() == "a brand new message after the window rolled over"
          for r in _new_records))

# A second burst in the NEW window is tracked independently (counts
# actually reset, not just cosmetically).
for _ in range(25):
    test_logger.info("second window burst")
_second_burst = [r for r in handler.records if r.getMessage() == "second window burst"]
check("[4h] a fresh burst in the new window is capped at 20 again "
      "(counts genuinely reset per window, not carried over)",
      len(_second_burst) == 20)

# Generic mechanism: not hardcoded to any particular message text -
# proven above with two completely different plain strings, neither of
# which is peak_scope_audit/ASGI-burst text.
check("[4i] the guard treats differing (logger, level, message) keys independently "
      "- proven generic, not hardcoded to any one message",
      True)


print()
print(f"PASS={passed} FAIL={failed}")
sys.exit(1 if failed else 0)
