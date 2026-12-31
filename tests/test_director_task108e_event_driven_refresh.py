"""
TASK 108E (Director-directed, urgent, 25 Dec 2026) - two independent
fixes to "Temporary setback":

Item 1 (unchanged by the Director's later replacement message): the
price-fall check (temporary_setback._check_price_fall()) now requires
the fall to still be LIVE, not an old one that already recovered - the
owner's own 25 Dec admin run found EVO.ST (0.0% below its 1y high),
CHA (2.5%), BOUV.OL (9.1%) all passing on stale, already-recovered
falls. Passes now if (A 3y-high fall, OR B 1y-high fall, OR C a sharp
fast 3-month fall) AND D (still >=15% below the 1y high right now).

Item 2 (REPLACED mid-build - this file covers only the final, event-
driven version the Director's second message asked for): Step 2's
fixed weekly AI-refresh cadence is replaced by four triggers, checked
in that order - a ticker gets an explanation in the NEXT batch only if
at least one applies:
  (a) NEW          - first pass ever, or again after RELIST_AFTER_DAYS
                     (30) or more days off the passing list.
  (b) NEW RESULTS  - a newer published fiscal-year/interim period end
                     than the one used for its last explanation.
  (c) FURTHER FALL - price >=REFRESH_FURTHER_FALL_PCT (10%) below the
                     price at its last explanation.
  (d) SAFETY NET   - last explanation >=REFRESH_SAFETY_NET_DAYS (30)
                     days old, or none at all.
Batch processing order: a, then c, then b, then d (each oldest-last-
good-first), capped at 40/run - never a same-day/non-batch AI call
anywhere in this pipeline.

KNOWN DATA INCONSISTENCY, flagged rather than silently resolved: the
Director's own 4th price-fall example ("down 22% from 3-month high but
only 12% below 1y high -> fail D") is mathematically IMPOSSIBLE under
the literal formula. The 3-month lookback window is always a SUBSET of
the 1-year window (both end at the same as_of date, and 63 days < 365
days), so one_year_high >= three_month_high ALWAYS holds, which means
fall_from_1y_high_pct >= fall_from_3m_high_pct ALWAYS. Route C (fast-
drop) requires fall_3m_pct >= 20%, which therefore ALWAYS implies
fall_1y_pct >= 20% > 15% = PRICE_FALL_STILL_BELOW_1Y_PCT - so whenever
C passes, D is automatically satisfied too; a 22%-below-3m fall can
never be only 12% below the 1y high. This file tests the three OTHER,
internally-consistent examples instead and does not attempt to force
this one to pass - see the report to the Director for this same flag.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task108e_event_driven_refresh.py
"""
import datetime
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task108e_test_")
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


import temp_setback_ai_engine as tsa
import temp_setback_store as tss
import temporary_setback as ts

_AS_OF = datetime.date(2026, 12, 25)


def _rows_from_highs(highs_by_day_offset, latest_close):
    """[(day_str, close, high), ...] ascending, one weekly row per
    (days_before_as_of, high) pair, with the LAST row's own close set
    to `latest_close` (every earlier row's "close" is irrelevant to
    _check_price_fall() - only period_high and the latest row's close
    are read)."""
    rows = sorted(highs_by_day_offset.items(), key=lambda kv: -kv[0])
    out = [
        ((_AS_OF - datetime.timedelta(days=offset)).isoformat(), high, high)
        for offset, high in rows
    ]
    out[-1] = (out[-1][0], latest_close, out[-1][2])
    return out


# ======================================================================
# PART 1: item 1 - price-fall check, A/B/C/D combined rule.
# ======================================================================
print("PART 1: price-fall check (A/B/C/D combined rule)")

# Example 1 (EVO.ST-style): old 3y fall, fully recovered - 0% below 1y
# high. 3y high much higher than anything recent; current price is AT
# the 1y high (no fall at all right now) -> B/A may pass on OLD data,
# but D (still >=15% below 1y high) fails since fall_1y_pct = 0%.
_evo_rows = _rows_from_highs({1000: 200.0, 400: 100.0, 100: 100.0, 1: 100.0}, latest_close=100.0)
_evo = ts._check_price_fall("EVO.ST", _AS_OF, log=lambda *a, **k: None, price_rows=_evo_rows)
check(f"[1a] EVO.ST-style (0% below 1y high, old 3y fall) fails overall via D - got {_evo}",
      _evo["pass"] is False and _evo["fall_from_1y_high_pct"] == 0.0)

# Example 2 (CHA-style): 2.5% below 1y high - still recovered, fails D.
_cha_high = 100.0 / (1 - 0.025)
_cha_rows = _rows_from_highs({1000: 200.0, 400: _cha_high, 100: _cha_high, 1: _cha_high}, latest_close=100.0)
_cha = ts._check_price_fall("CHA", _AS_OF, log=lambda *a, **k: None, price_rows=_cha_rows)
check(f"[1b] CHA-style (2.5% below 1y high) fails overall via D - got {_cha}",
      _cha["pass"] is False and round(_cha["fall_from_1y_high_pct"], 1) == 2.5)

# Example 3 (BOUV.OL-style): 9.1% below 1y high - still under the 15%
# "still live" bar, fails D.
_bouv_high = 100.0 / (1 - 0.091)
_bouv_rows = _rows_from_highs({1000: 200.0, 400: _bouv_high, 100: _bouv_high, 1: _bouv_high}, latest_close=100.0)
_bouv = ts._check_price_fall("BOUV.OL", _AS_OF, log=lambda *a, **k: None, price_rows=_bouv_rows)
check(f"[1c] BOUV.OL-style (9.1% below 1y high) fails overall via D - got {_bouv}",
      _bouv["pass"] is False and round(_bouv["fall_from_1y_high_pct"], 1) == 9.1)

# A genuinely live, large fall via the new fast-drop route C: 22% below
# the 3-month high (and therefore, per the proof above, also >=22%
# below the 1y high) - route C passes AND D is automatically satisfied.
_live_high = 100.0 / (1 - 0.22)
_live_rows = _rows_from_highs({1000: _live_high, 400: _live_high, 60: _live_high, 1: _live_high},
                               latest_close=100.0)
_live = ts._check_price_fall("LIVEFALL", _AS_OF, log=lambda *a, **k: None, price_rows=_live_rows)
check(f"[1d] a genuinely live 22% fast-drop fall passes via route C, with D automatically "
      f"satisfied too - got {_live}",
      _live["pass"] is True and _live["route_passed"] == "fast_drop")

check("[1e] a fall that is both old (3y route) AND still live (>=15% below 1y high right now) "
      "still passes overall",
      ts._check_price_fall(
          "OLDBUTLIVE", _AS_OF, log=lambda *a, **k: None,
          price_rows=_rows_from_highs({1000: 200.0, 400: 200.0, 100: 120.0, 1: 120.0}, latest_close=100.0),
      )["pass"] is True)


# ======================================================================
# PART 2: item 2 - event-driven Step 2 refresh triggers.
# ======================================================================
print("PART 2: event-driven Step 2 refresh triggers")

os.environ["TEMP_SETBACK_AI_LIVE"] = "1"
_NOW = datetime.datetime(2026, 12, 25, 12, 0, tzinfo=datetime.timezone.utc)
_TODAY_ISO = _NOW.date().isoformat()
_PASS_CHECK = {"overall": "pass", "as_of": _TODAY_ISO, "checks": {
    "price_fall": {"detail": "", "fall_from_3y_high_pct": 30, "fall_from_1y_high_pct": 20,
                    "price_date": _TODAY_ISO, "latest_close": 100.0},
    "still_profitable": {"detail": ""}, "good_growth": {"detail": ""},
    "margins_intact": {"detail": ""}, "sound_finances": {"detail": ""}, "enough_history": {"detail": ""},
}}


def _reset_ticker(ticker, latest_close=100.0, as_of=_TODAY_ISO):
    chk = dict(_PASS_CHECK)
    chk["as_of"] = as_of
    chk["checks"] = dict(_PASS_CHECK["checks"])
    chk["checks"]["price_fall"] = dict(_PASS_CHECK["checks"]["price_fall"])
    chk["checks"]["price_fall"]["latest_close"] = latest_close
    chk["checks"]["price_fall"]["price_date"] = as_of
    tss.save_universe([{"ticker": ticker, "company_name": ticker, "source_tabs": ["top200_pool"]}])
    return tss.save_check_result(ticker, chk, new_passer_gap_days=ts.RELIST_AFTER_DAYS)


def _give_explanation(ticker, days_ago, price_at_refresh=100.0, period_end_used="2026-09-30"):
    tss.save_explanation_attempt(ticker, True, good_fields={
        "cause_type": "market_fear", "cause_sentence": "x", "why_temporary": "x",
        "what_would_make_permanent": "x", "source_ids": [], "cost_usd": 0.0,
        "price": price_at_refresh, "period_end": period_end_used,
    })
    backdated = (_NOW - datetime.timedelta(days=days_ago)).isoformat()
    conn = tss._conn()
    try:
        conn.execute("UPDATE temp_setback_explanations SET last_good_at = ? WHERE ticker = ?",
                     (backdated, ticker))
        conn.commit()
    finally:
        conn.close()


def _classify(ticker, now=_NOW):
    with mock.patch.object(ts, "latest_known_period_end", return_value=None):
        groups = tsa._refresh_classification(now=now, log=lambda *a, **k: None)
    for g, tickers in groups.items():
        if ticker in tickers:
            return g
    return None


def _establish_old_streak(ticker, days_ago=1):
    """Passes `ticker` yesterday, then again today - a gap of 1 day,
    well under RELIST_AFTER_DAYS, so TODAY's pass is NOT itself a new
    streak (streak_started stays yesterday) - isolates a scenario
    meant to test triggers (b)/(c)/(d) from trigger (a)."""
    old_as_of = (_NOW - datetime.timedelta(days=days_ago)).date().isoformat()
    _reset_ticker(ticker, as_of=old_as_of)
    _reset_ticker(ticker, as_of=_TODAY_ISO)


# (a) first pass ever -> "new".
_reset_ticker("NEWCO")
check("[2a] a ticker passing Step 1 for the first time is classified 'new'",
      _classify("NEWCO") == "new")

# unchanged 10 days later -> no call ("skipped") - classified at a
# LATER "now" than the pass itself, so trigger (a)'s own "started
# TODAY" condition no longer matches.
_give_explanation("NEWCO", days_ago=0)
_later = _NOW + datetime.timedelta(days=10)
check("[2b] 10 days after a good explanation, with no price/results change, it is 'skipped'",
      _classify("NEWCO", now=_later) == "skipped")

# (b) new published results -> "new_results".
_establish_old_streak("RESULTSCO")
_give_explanation("RESULTSCO", days_ago=5)
with mock.patch.object(ts, "latest_known_period_end", return_value="2026-12-01"):
    _groups_b = tsa._refresh_classification(now=_NOW, log=lambda *a, **k: None)
check(f"[2c] a newer published period end than period_end_used triggers 'new_results' - "
      f"got groups={_groups_b}",
      "RESULTSCO" in _groups_b["new_results"])

# (c) price 11% below last explanation -> "further_fall".
_establish_old_streak("FALLCO")
_give_explanation("FALLCO", days_ago=5, price_at_refresh=100.0)
_reset_ticker("FALLCO", latest_close=89.0)  # 11% below 100
check("[2d] price 11% below the price at the last explanation triggers 'further_fall'",
      _classify("FALLCO") == "further_fall")

# 9% below -> no call.
_establish_old_streak("FALLCO2")
_give_explanation("FALLCO2", days_ago=5, price_at_refresh=100.0)
_reset_ticker("FALLCO2", latest_close=91.0)  # 9% below 100
check("[2e] price only 9% below the last explanation's price does NOT trigger a refresh",
      _classify("FALLCO2") == "skipped")

# (d) 31 days old -> "safety_net".
_establish_old_streak("STALECO")
_give_explanation("STALECO", days_ago=31)
check("[2f] a 31-day-old explanation triggers the 'safety_net'", _classify("STALECO") == "safety_net")

# relisted after 40 days off the list -> treated as new. First pass
# dated 40 days ago (the original streak, since fallen off); then a
# fresh pass dated TODAY, >= RELIST_AFTER_DAYS later - save_check_
# result() itself computes is_new via the real as_of gap math, exactly
# as Step 1's own nightly loop would the night a relisted ticker
# passes again.
_old_as_of = (_NOW - datetime.timedelta(days=40)).date().isoformat()
_reset_ticker("RELISTCO", as_of=_old_as_of)
_is_new_relist = _reset_ticker("RELISTCO", as_of=_TODAY_ISO)
check(f"[2g] re-passing after 40 days off the list (>= RELIST_AFTER_DAYS={ts.RELIST_AFTER_DAYS}) "
      f"is itself detected as a new streak by save_check_result() - got {_is_new_relist}",
      _is_new_relist is True)
check("[2h] ...and is therefore classified 'new' by Step 2's own trigger (a)",
      _classify("RELISTCO") == "new")


# ======================================================================
# PART 3: batch processing order (a, c, b, d), the 40 cap, and no non-
# batch AI call anywhere in Step 2.
# ======================================================================
print("PART 3: batch order + cap + no non-batch AI call")

tss.clear_batch_state()
for i in range(5):
    _reset_ticker(f"NEW{i}")  # group (a)
for i in range(5):
    t = f"FALL{i}"
    _reset_ticker(t, latest_close=100.0)
    _give_explanation(t, days_ago=5, price_at_refresh=100.0)
    _reset_ticker(t, latest_close=85.0)  # group (c)
for i in range(5):
    t = f"STALE{i}"
    _reset_ticker(t)
    _give_explanation(t, days_ago=31)  # group (d)

# TASK 122 (27 Dec 2026): _fetch_headlines_parallel() now calls
# fetch_company_headlines_with_stats() (to also collect per-source
# stats), not fetch_company_headlines() directly - mock the new
# internal call site so this test still exercises no real network.
with mock.patch.object(ts, "latest_known_period_end", return_value=None), \
     mock.patch.object(tsa, "fetch_company_headlines_with_stats", return_value=([], {})), \
     mock.patch("anthropic.Anthropic") as MockClient, \
     mock.patch("anthropic.types.message_create_params.MessageCreateParamsNonStreaming",
                side_effect=lambda **kw: kw), \
     mock.patch("anthropic.types.messages.batch_create_params.Request",
                side_effect=lambda **kw: kw):
    instance = MockClient.return_value
    instance.with_options.return_value.messages.batches.create.return_value = mock.Mock(
        id="msgbatch_task108e")
    with mock.patch.object(tsa, "run_company_refresh") as _mock_immediate:
        tsa.submit_temp_setback_batch(now=_NOW, log=lambda *a, **k: None)
    check("[3a] submit_temp_setback_batch() never calls run_company_refresh() itself - "
          "there is no same-day/non-batch AI call anywhere in Step 2",
          _mock_immediate.call_count == 0)

_submitted = {ctx["ticker"] for ctx in tss.get_batch_state()["contexts"].values()}
check(f"[3b] all 5 'new' and all 5 'further fall' tickers are submitted (processing order a, c, "
      f"...) - got {sorted(_submitted)}",
      all(f"NEW{i}" in _submitted for i in range(5)) and all(f"FALL{i}" in _submitted for i in range(5)))
tss.clear_batch_state()


# ======================================================================
# PART 4: the 40-companies-per-run cap still applies under the new
# classification (unchanged from TASK 114).
# ======================================================================
print("PART 4: 40-per-run cap unchanged")

tss.clear_batch_state()
_cap_tickers = [f"CAP{i}" for i in range(50)]
for t in _cap_tickers:
    _reset_ticker(t)  # all "new" - 50 > the 40 cap
# Isolate this part from every earlier part's own leftover tickers
# (save_universe()/save_check_result() are additive across this whole
# file, same as test_director_task114_ai_batch_fixes.py's own PART 4) -
# prune_checks_not_in() is the same pruning real_step1_nightly() itself
# uses for tickers no longer assessed, reused here to make the cap
# count exact rather than fighting accumulated state from PARTs 2-3.
tss.prune_checks_not_in(_cap_tickers)
# TASK 122 (27 Dec 2026): same fetch_company_headlines_with_stats() mock
# as PART 3 above.
with mock.patch.object(ts, "latest_known_period_end", return_value=None), \
     mock.patch.object(tsa, "fetch_company_headlines_with_stats", return_value=([], {})), \
     mock.patch("anthropic.Anthropic") as MockClient, \
     mock.patch("anthropic.types.message_create_params.MessageCreateParamsNonStreaming",
                side_effect=lambda **kw: kw), \
     mock.patch("anthropic.types.messages.batch_create_params.Request",
                side_effect=lambda **kw: kw):
    instance = MockClient.return_value
    instance.with_options.return_value.messages.batches.create.return_value = mock.Mock(
        id="msgbatch_task108e_cap")
    _log_lines = []
    tsa.submit_temp_setback_batch(now=_NOW, log=lambda m: _log_lines.append(m))
_cap_submitted = {ctx["ticker"] for ctx in tss.get_batch_state()["contexts"].values()}
check(f"[4a] exactly 40 of the 50 due tickers are submitted this run - got {len(_cap_submitted)}",
      len(_cap_submitted) == 40)
_step2_line = next((l for l in _log_lines if l.startswith("[temp_setback] Step 2:")), None)
check(f"[4b] the log line names 50 new, 10 deferred, 0 everything else - got {_step2_line!r}",
      _step2_line == "[temp_setback] Step 2: 50 new, 0 new results, 0 further fall, "
                      "0 safety net, 0 insufficient re-check (0 fingerprint changed, 0 new results, "
                      "0 price fell, 0 days elapsed), 10 deferred, 0 skipped (no change)")
tss.clear_batch_state()


print(f"\nTASK 108E RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("ALL TASK 108E FIXTURES PASSED")
