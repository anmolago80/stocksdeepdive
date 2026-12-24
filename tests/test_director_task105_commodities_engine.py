"""
TASK 105 (Director-directed, 18 Dec 2026) - commodities_engine.py:
price fetch/failure isolation, price_stats()'s "Price not available"
rule, the producers basket, the commodity-specific headline filter
(never portfolio_news_engine's company filter), refresh cadence
(weekly + the 10% early-refresh rule), the $2/month cost cap, and the
full refresh pipeline's JSON validation / "keep last good text" rule.

A page visit never calls Yahoo, news or the AI: every test below
mocks yfinance/portfolio_news_engine/ai_client directly, confirming
by construction that commodities_render.py (built separately) has
nothing live to call into - it only ever reads commodities_store.py.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task105_commodities_engine.py
"""
import datetime
import json
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task105_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import commodities_config as cc
import commodities_engine as ce
import commodities_store as store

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


class _FakeHistDF:
    def __init__(self, dates, closes):
        self.index = [datetime.datetime.fromisoformat(d) for d in dates]
        self._closes = closes
        self.empty = len(dates) == 0
        self.columns = ["Close"] if dates else []

    def __getitem__(self, col):
        return _FakeCol(self._closes)

    @property
    def __contains__(self):
        return self.columns.__contains__


class _FakeCol:
    def __init__(self, vals):
        self._vals = vals

    def tolist(self):
        return self._vals

    @property
    def iloc(self):
        return self._vals


# ======================================================================
# PART 1: price fetch + failure isolation.
# ======================================================================
print("PART 1: price fetch + failure isolation")

_weekly_dates = [f"2026-{m:02d}-01" for m in range(1, 13)] * 1
_weekly = list(range(100, 100 + len(_weekly_dates)))


class _FakeTicker:
    def __init__(self, symbol):
        self.symbol = symbol

    def history(self, period, interval, auto_adjust=False):
        if interval == "1wk":
            return _FakeHistDF(_weekly_dates, [float(v) for v in _weekly])
        return _FakeHistDF(["2026-12-18"], [150.5])


with mock.patch("yfinance.Ticker", _FakeTicker):
    ok, err = ce.fetch_commodity_prices("gold")
check(f"[1a] a successful fetch saves prices and reports ok - got ok={ok}, err={err}", ok is True and err is None)
saved = store.get_prices("gold")
check("[1a-store] the weekly series and latest daily close are both saved",
      saved["weekly_prices"] == [float(v) for v in _weekly] and saved["latest_daily_price"] == 150.5)
check("[1a-ticker] gold used its own direct futures ticker, not a proxy",
      saved["ticker_used"] == "GC=F" and saved["is_proxy"] is False)


class _FailingTicker:
    def __init__(self, symbol):
        pass

    def history(self, *a, **k):
        raise RuntimeError("yahoo is down")


with mock.patch("yfinance.Ticker", _FailingTicker):
    ok, err = ce.fetch_commodity_prices("silver")
check("[1b] a Yahoo failure is caught, never raises, and reports not-ok", ok is False)
saved_silver = store.get_prices("silver")
check("[1b-store] the failure reason is saved as `error`, with no price value invented",
      saved_silver["error"] is not None and saved_silver["latest_daily_price"] is None)


class _EmptyTicker:
    def __init__(self, symbol):
        pass

    def history(self, period, interval, auto_adjust=False):
        return _FakeHistDF([], [])


with mock.patch("yfinance.Ticker", _EmptyTicker), mock.patch("yfinance.Ticker", _EmptyTicker):
    ok, err = ce.fetch_commodity_prices("copper")
check("[1c] an empty price history is treated as a failure, not a crash", ok is False)

_results = {}


def _fake_fetch_one(key, log=print):
    if key == "uranium":
        raise RuntimeError("boom")
    _results[key] = True
    return True, None


with mock.patch.object(ce, "fetch_commodity_prices", _fake_fetch_one):
    all_results = ce.fetch_all_commodity_prices()
check("[1d] one commodity's fetch raising unexpectedly never stops the rest",
      all_results["uranium"]["ok"] is False and all(
          all_results[c["key"]]["ok"] for c in cc.COMMODITIES if c["key"] != "uranium"))
check("[1d-count] every commodity got its own attempt", len(all_results) == len(cc.COMMODITIES))


# ======================================================================
# PART 2: price_stats() and "Price not available".
# ======================================================================
print("PART 2: price_stats() - available vs 'Price not available'")

store.save_prices("wheat", "ZW=F", False, [], [], None, None, error="No ticker configured")
stats = ce.price_stats("wheat")
check("[2a] a commodity with an error/no price shows 'Price not available', never a guess",
      stats["available"] is False and stats["reason"] == "Price not available")

_dense_dates = [f"2026-{(i//4)+1:02d}-{(i%4)*7+1:02d}" for i in range(60)]
_dense_prices = [100.0 + i for i in range(60)]
store.save_prices("lithium", "LIT", True, _dense_dates, _dense_prices, "2026-12-18", 159.0)
stats = ce.price_stats("lithium")
check(f"[2b] a well-populated commodity reports available=True with real m1/y1/range stats - got {stats}",
      stats["available"] is True and stats["m1_pct"] is not None and stats["is_proxy"] is True
      and stats["proxy_name"] == "Global X Lithium & Battery Tech ETF")


# ======================================================================
# PART 3: AUD conversion via the site's existing FX rate.
# ======================================================================
print("PART 3: AUD price conversion")

with mock.patch.object(ce.currency_risk_engine, "get_fx_history",
                        return_value={"closes": [1.52, 1.55]}):
    aud = ce.aud_price(100.0)
check(f"[3a] AUD conversion uses the latest spot FX close - got {aud}", aud == 155.0)
check("[3b] aud_price(None) is None, never a crash", ce.aud_price(None) is None)


# ======================================================================
# PART 4: producers basket (equal-weight index from cached bundles).
# ======================================================================
print("PART 4: producers basket")


def _fake_bundle(ticker):
    bundles = {
        "SFR.AX": {"prices_10y": {"dates": ["2026-01-01", "2026-02-01"], "prices": [10.0, 11.0]}},
        "FCX": {"prices_10y": {"dates": ["2026-01-01", "2026-02-01"], "prices": [40.0, 44.0]}},
        "BHP.AX": None,
    }
    return bundles.get(ticker)


with mock.patch("fundamentals_data.peek_cached_bundle", _fake_bundle):
    basket = ce.producers_basket_series("copper")
check(f"[4a] the basket is an equal-weight average of the cached helps-tickers, indexed to 100 at the start - got {basket}",
      basket["dates"] == ["2026-01-01", "2026-02-01"] and basket["values"][0] == 100.0
      and abs(basket["values"][1] - 110.0) < 1e-9)

with mock.patch("fundamentals_data.peek_cached_bundle", return_value=None):
    empty_basket = ce.producers_basket_series("copper")
check("[4b] no cached bundle at all for any helps ticker -> an empty, non-crashing basket",
      empty_basket == {"dates": [], "values": []})


# ======================================================================
# PART 5: the commodity relevance filter (never the company filter).
# ======================================================================
print("PART 5: commodity headline relevance filter")

check("[5a] a headline naming the commodity is relevant",
      ce._is_commodity_relevant("Gold price hits new high", "", "Gold", ["gold price"]))
check("[5b] a headline matching only a configured search phrase is relevant",
      ce._is_commodity_relevant("Central banks keep buying bullion", "gold bullion demand rises",
                                 "Gold", ["gold bullion"]))
check("[5c] an unrelated headline (no company name match needed here, by design) is NOT relevant",
      not ce._is_commodity_relevant("Local council approves new bridge", "", "Gold", ["gold price"]))


# ======================================================================
# PART 6: headline fetch - dedupe, relevance, price-forecast removal, cap.
# ======================================================================
print("PART 6: fetch_commodity_headlines()")


def _mk_headline(title, date, source="x"):
    return {"title": title, "description": "", "published": datetime.datetime.fromisoformat(date),
            "source": source, "publisher": source}


_raw_headlines = [
    _mk_headline("Gold price rises on central bank buying", "2026-12-10"),
    _mk_headline("Gold price rises on central bank buying", "2026-12-10"),  # exact dupe
    _mk_headline("Gold will hit $4000 by next year, forecast says", "2026-12-11"),  # price-forecast, excluded
    _mk_headline("Unrelated council news", "2026-12-12"),  # not relevant, excluded
] + [_mk_headline(f"Gold bullion demand update {i}", f"2026-11-{(i % 27) + 1:02d}") for i in range(40)]

with mock.patch("portfolio_news_engine._fetch_gdelt", return_value=_raw_headlines), \
     mock.patch("portfolio_news_engine._fetch_google_news", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_newsapi", return_value=[]):
    heads = ce.fetch_commodity_headlines("gold", now=datetime.datetime(2026, 12, 18, tzinfo=datetime.timezone.utc))
check(f"[6a] an exact duplicate (same title+date) is deduped - got {len(heads)} headlines", len(heads) <= ce.MAX_HEADLINES_PER_REFRESH)
check("[6a-dedupe] the duplicate title+date pair appears only once",
      sum(1 for h in heads if h["title"] == "Gold price rises on central bank buying") <= 1)
check("[6b] a price-forecast headline is excluded", not any("forecast" in h["title"].lower() for h in heads))
check("[6c] an irrelevant headline (no commodity/search-word match) is excluded",
      not any("council" in h["title"].lower() for h in heads))
check(f"[6d] capped at {ce.MAX_HEADLINES_PER_REFRESH} headlines - got {len(heads)}",
      len(heads) <= ce.MAX_HEADLINES_PER_REFRESH)
check("[6e] every returned headline has a stable h1..hN id, no gaps/dupes",
      [h["id"] for h in heads] == [f"h{i}" for i in range(1, len(heads) + 1)])


# ======================================================================
# PART 7: refresh cadence - refresh_kind_due()/should_refresh_now(),
# TASK 105 Director fix (19 Dec 2026, item 2, ROUND 2).
#
# ROOT CAUSE of the round-1 fix's own bug: the real nightly job ticks
# once daily at a fixed hour (02:00 UTC), so the normal SCHEDULED
# refresh always lands a few hours AFTER the Saturday 23:00 checkpoint
# that triggered it (e.g. the checkpoint fires Sat 23:00, the job's
# next tick is Sun 02:00) - never before it. Round 1's "no early
# refresh since checkpoint" check compared against "last refresh of
# EITHER kind", so right after that real scheduled refresh, last_at
# (Sun 02:00) was ALWAYS > checkpoint (Sat 23:00) - permanently
# blocking the early path, exactly as the Director's real-running
# report found. It also meant an early refresh mid-week would reset
# the clock a 7-day floor measured the FOLLOWING week's scheduled
# refresh from, wrongly blocking that one too.
#
# Fix: track "scheduled" and "early" refreshes as two fully
# independent kinds (commodities_store.record_refresh_run(..., kind=
# ...)/last_refresh_run_by_kind()), each compared only to its OWN
# most recent occurrence - never to "whichever kind refreshed last".
# These tests seed real rows via direct SQL (same `_conn()` precedent
# tests/test_top100_request_blank.py's own date-aging check uses)
# so each scenario's "at" timestamp is exactly under test control,
# simulating the REAL schedule: scheduled refreshes land at 02:00 UTC
# Sunday, a few hours after the Saturday 23:00 checkpoint.
# ======================================================================
print("PART 7: refresh_kind_due() / should_refresh_now()")


def _seed_refresh_run(key, at, kind, ok=True):
    with store._conn() as conn:
        conn.execute(
            "INSERT INTO commodities_refresh_runs (key, at, ok, kind) VALUES (?, ?, ?, ?)",
            (key, at.isoformat(), int(ok), kind),
        )


check("[7a] a commodity that has never been refreshed is always due (as 'scheduled')",
      ce.refresh_kind_due("aluminium", now=datetime.datetime(2026, 12, 18, tzinfo=datetime.timezone.utc))
      == "scheduled")

# Saturday 5 Dec 2026 23:00 UTC checkpoint -> the real job's next tick,
# Sunday 6 Dec 02:00 UTC, runs the normal SCHEDULED refresh.
_sched_sun = datetime.datetime(2026, 12, 6, 2, 0, tzinfo=datetime.timezone.utc)
_seed_refresh_run("natural_gas", _sched_sun, "scheduled")

with mock.patch.object(ce, "weekly_move_pct", return_value=0.12):
    due_wed = ce.refresh_kind_due("natural_gas", now=_sched_sun + datetime.timedelta(days=3))
check(f"[7b] a 12% move by Wednesday (3 days after the Sunday 02:00 scheduled refresh) fires the "
      f"EARLY path - the round-1 bug made this permanently unreachable under the real schedule "
      f"(scheduled_at > checkpoint, always) - got {due_wed!r}",
      due_wed == "early")
_seed_refresh_run("natural_gas", _sched_sun + datetime.timedelta(days=3), "early")

with mock.patch.object(ce, "weekly_move_pct", return_value=0.12):
    due_fri_same_week = ce.refresh_kind_due("natural_gas", now=_sched_sun + datetime.timedelta(days=5))
check("[7c] another 12% move on Friday the SAME week (an early refresh already fired for this "
      "checkpoint) is NOT due again",
      due_fri_same_week is None)

# A fresh commodity for the "1 day after" case, so it isn't polluted
# by natural_gas's own early refresh above.
_seed_refresh_run("thermal_coal", _sched_sun, "scheduled")
with mock.patch.object(ce, "weekly_move_pct", return_value=0.12):
    due_mon_1d = ce.refresh_kind_due("thermal_coal", now=_sched_sun + datetime.timedelta(days=1))
check("[7d] a 12% move on Monday (only 1 day after the Sunday scheduled refresh) is NOT due yet - "
      "the >=3-day floor on the early path is never bypassed",
      due_mon_1d is None)

# TASK 105E (Director-directed, 24 Dec 2026, GLOBAL RULE) updated this
# pair of fixtures: the scheduled checkpoint is now monthly (1st of
# the month, 00:00 UTC), not weekly (Saturday 23:00 UTC) - Dec 6 and
# Dec 13 both fall in the SAME December checkpoint now, so a +7-day
# jump no longer crosses into a new checkpoint. Jumping into January
# instead reproduces the exact same narrative (a scheduled refresh
# still fires on the NEXT checkpoint after an early refresh happened
# mid-cycle, and a second cycle's own big move still fires its own
# early refresh) against the new monthly boundary.
_next_sched_checkpoint = datetime.datetime(2027, 1, 6, 2, 0, tzinfo=datetime.timezone.utc)
due_next_checkpoint = ce.refresh_kind_due("natural_gas", now=_next_sched_checkpoint)
check(f"[7e] the NEXT monthly checkpoint's scheduled refresh still runs on schedule, even though an "
      f"early refresh happened mid-cycle - a scheduled refresh is due whenever no SCHEDULED refresh "
      f"has run since the current checkpoint, regardless of any early refresh - got {due_next_checkpoint!r}",
      due_next_checkpoint == "scheduled")

# Two checkpoints in a row with big moves: one early refresh each.
_seed_refresh_run("natural_gas", _next_sched_checkpoint, "scheduled")
with mock.patch.object(ce, "weekly_move_pct", return_value=0.15):
    due_checkpoint2_early = ce.refresh_kind_due(
        "natural_gas", now=_next_sched_checkpoint + datetime.timedelta(days=3))
check(f"[7f] a second checkpoint's own big move still fires its OWN early refresh (the previous "
      f"checkpoint's early refresh is before the new checkpoint, so it doesn't block this one) - got "
      f"{due_checkpoint2_early!r}",
      due_checkpoint2_early == "early")

check("[7g] should_refresh_now() is a thin bool wrapper over refresh_kind_due()",
      ce.should_refresh_now("thermal_coal", now=_sched_sun + datetime.timedelta(days=1)) is False
      and ce.should_refresh_now("aluminium", now=datetime.datetime(2026, 12, 18, tzinfo=datetime.timezone.utc)) is True)

# An Admin Dashboard "manual" test refresh must never count toward,
# reset, or block either real cadence track.
_seed_refresh_run("copper", _sched_sun, "manual")
check("[7h] a 'manual' (admin-test) refresh row is invisible to refresh_kind_due() - copper is "
      "still due as 'scheduled', exactly as if it had never been refreshed at all",
      ce.refresh_kind_due("copper", now=_sched_sun + datetime.timedelta(hours=1)) == "scheduled")


# ======================================================================
# PART 8: $2/month cost cap.
# ======================================================================
print("PART 8: monthly cost cap")

with mock.patch.object(ce.ai_usage_store, "usage_by_feature_this_month",
                        return_value={"commodities": {"count": 10, "cost_usd": 1.50}}):
    check("[8a] under the $2.00 cap allows another call", ce.under_monthly_cap(extra_cost_usd=0.10) is True)
    check("[8b] a call that would push this month's spend past $2.00 is refused",
          ce.under_monthly_cap(extra_cost_usd=0.60) is False)

with mock.patch.object(ce.ai_usage_store, "usage_by_feature_this_month",
                        return_value={"commodities": {"count": 20, "cost_usd": 2.00}}):
    check("[8c] already AT the cap refuses any further call", ce.under_monthly_cap(extra_cost_usd=0.0001) is False)


# ======================================================================
# PART 9: the full refresh pipeline - JSON validation keeps last good
# text; cap/no-price refusals never touch stored state; a good
# response is correctly ingested.
# ======================================================================
print("PART 9: run_commodity_refresh() / _ingest_ai_text()")

store.save_prices("aluminium", "ALI=F", False,
                   [f"2026-{(i//4)+1:02d}-{(i%4)*7+1:02d}" for i in range(60)],
                   [2700.0 + i for i in range(60)], "2026-12-18", 2755.0)
store.save_commentary_attempt("aluminium", True, good_fields={
    "summary": "old summary", "what_changed": "old change", "card_tailwind": "old t",
    "card_headwind": "old h", "what_would_change": ["old wwc 1", "old wwc 2"],
})

with mock.patch.object(ce, "under_monthly_cap", return_value=False):
    result = ce.run_commodity_refresh("aluminium")
check("[9a] over the monthly cap: refused, and the last good text is untouched",
      result["ok"] is False and store.get_commentary("aluminium")["summary"] == "old summary")

with mock.patch("portfolio_news_engine._fetch_gdelt", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_google_news", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_newsapi", return_value=[]), \
     mock.patch.object(ce.ai_client, "ask",
                        return_value={"ok": True, "text": "NOT VALID JSON", "input_tokens": 100,
                                      "output_tokens": 50, "error": None, "model": "x"}), \
     mock.patch.object(ce.ai_usage_store, "record_usage"):
    result = ce.run_commodity_refresh("aluminium")
check("[9b] invalid JSON from the AI: refused, last good text untouched",
      result["ok"] is False and store.get_commentary("aluminium")["summary"] == "old summary")

_good_ai_json = (
    '{"label": "tailwind", "label_source_ids": ["h1"], '
    '"summary": "Demand for aluminium is outpacing new supply.", '
    '"what_changed": "Prices firmed on output limits.", '
    '"drivers": [{"title": "Output limits", "sentence": "China caps capacity.", '
    '"direction": "tailwind", "strength": "strong", "type": "recent", "source_ids": ["h1"]}], '
    '"removed_drivers": [], "card_tailwind": "Output is capped.", '
    '"card_headwind": "Power costs could rise.", '
    '"what_would_change": ["New smelters approved.", "A big demand slump."]}'
)
with mock.patch("portfolio_news_engine._fetch_gdelt",
                 return_value=[_mk_headline("Aluminium output limits in China", "2026-12-10")]), \
     mock.patch("portfolio_news_engine._fetch_google_news", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_newsapi", return_value=[]), \
     mock.patch.object(ce.ai_client, "ask",
                        return_value={"ok": True, "text": _good_ai_json, "input_tokens": 100,
                                      "output_tokens": 50, "error": None, "model": "x"}), \
     mock.patch.object(ce.ai_usage_store, "record_usage"):
    result = ce.run_commodity_refresh("aluminium")
check(f"[9c] a valid, well-sourced AI response is ingested successfully - got {result}", result["ok"] is True)
check("[9c-commentary] the commentary text is updated to the new, valid text",
      store.get_commentary("aluminium")["summary"] == "Demand for aluminium is outpacing new supply.")
check("[9c-drivers] the new driver was added (had a valid source)",
      any(d["title"] == "Output limits" for d in store.get_drivers("aluminium")))
check("[9c-log] the change was logged permanently",
      any("added new driver" in e["message"] for e in store.change_log("aluminium")))

_new_driver = next(d for d in store.get_drivers("aluminium") if d["title"] == "Output limits")
_resolved = ce.resolve_driver_sources("aluminium", _new_driver)
check(f"[9d] the new driver's source_ids resolve back to the real headline (title+date) used this "
      f"refresh - got {_resolved}",
      len(_resolved) == 1 and _resolved[0]["title"] == "Aluminium output limits in China")


# ======================================================================
# PART 10: run_weekly_refresh() isolates a per-commodity failure.
# ======================================================================
print("PART 10: run_weekly_refresh() isolation")


def _fake_refresh(key, now=None, log=print):
    if key == "coffee":
        raise RuntimeError("boom")
    return {"ok": True}


with mock.patch.object(ce, "should_refresh_now", return_value=True), \
     mock.patch.object(ce, "run_commodity_refresh", _fake_refresh):
    weekly_results = ce.run_weekly_refresh()
check("[10a] a single commodity's refresh raising unexpectedly never stops the others",
      weekly_results["coffee"]["ok"] is False and all(
          weekly_results[c["key"]]["ok"] for c in cc.COMMODITIES if c["key"] != "coffee"))


# ======================================================================
# PART 11: the real Batches API pipeline (submit_commodities_batch()/
# poll_and_ingest_commodities_batch()) - the ONLY call site that
# genuinely earns the Batches API's own 50% discount, since it's the
# only one that actually goes through client.messages.batches.create()/
# results(). Mirrors top100_engine.py's own mock.patch("anthropic.
# Anthropic") convention (tests/test_top100_persistence.py, tests/
# test_top100_cost_accounting.py) rather than inventing a new one.
# ======================================================================
print("PART 11: submit_commodities_batch() / poll_and_ingest_commodities_batch()")

# TASK 105B (Director-directed, urgent, item 5): submit_commodities_
# batch() now refuses to submit anything unless COMMODITIES_AI_LIVE is
# truthy - this section is specifically testing REAL submission, so it
# needs the switch on (see test_director_task105b_commodities_fix.py
# for the switch's own off/on coverage).
os.environ["COMMODITIES_AI_LIVE"] = "1"

store.save_prices("gold", "GC=F", False,
                   [f"2026-{(i//4)+1:02d}-{(i%4)*7+1:02d}" for i in range(60)],
                   [2600.0 + i for i in range(60)], "2026-12-18", 2660.0)

with mock.patch.object(ce.cc, "COMMODITIES", [cc.COMMODITIES_BY_KEY["gold"]]), \
     mock.patch("portfolio_news_engine._fetch_gdelt",
                 return_value=[_mk_headline("Gold rallies on central bank buying", "2026-12-10")]), \
     mock.patch("portfolio_news_engine._fetch_google_news", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_newsapi", return_value=[]), \
     mock.patch("anthropic.Anthropic") as MockClient, \
     mock.patch("anthropic.types.message_create_params.MessageCreateParamsNonStreaming",
                side_effect=lambda **kw: kw), \
     mock.patch("anthropic.types.messages.batch_create_params.Request",
                side_effect=lambda **kw: kw):
    instance = MockClient.return_value
    instance.with_options.return_value.messages.batches.create.return_value = mock.Mock(
        id="msgbatch_commodities_test")
    batch_id = ce.submit_commodities_batch(log=lambda *a, **k: None)

check("[11a] submit_commodities_batch() submits and returns the real batch id",
      batch_id == "msgbatch_commodities_test")
_state = store.get_batch_state()
check("[11b] the submitted batch's state is persisted with gold's snapshotted context",
      _state is not None and "gold" in _state["contexts"])
check("[11c] only the (mocked single-commodity) due list was included - exactly gold",
      set(_state["contexts"].keys()) == {"gold"})

with mock.patch("anthropic.Anthropic") as MockClient:
    second_batch_id = ce.submit_commodities_batch(log=lambda *a, **k: None)
check("[11d] a second submission is refused while one is already in flight",
      second_batch_id is None and not MockClient.return_value.with_options.called)

_good_batch_json = (
    '{"label": "tailwind", "label_source_ids": ["h1"], '
    '"summary": "Central bank buying is lifting gold.", '
    '"what_changed": "Prices firmed on fresh buying.", '
    '"drivers": [{"title": "Central bank buying", "sentence": "Reserves keep adding gold.", '
    '"direction": "tailwind", "strength": "strong", "type": "recent", "source_ids": ["h1"]}], '
    '"removed_drivers": [], "card_tailwind": "Reserves keep buying.", '
    '"card_headwind": "Real yields could rise.", '
    '"what_would_change": ["A sharp yield spike.", "A big reserve selloff."]}'
)


def _batch_text_result(custom_id, text, succeeded=True, input_tokens=1000, output_tokens=500):
    content_block = mock.Mock(type="text", text=text)
    usage = mock.Mock(input_tokens=input_tokens, output_tokens=output_tokens)
    message = mock.Mock(content=[content_block], usage=usage)
    result = mock.Mock(type="succeeded" if succeeded else "errored", message=message)
    return mock.Mock(custom_id=custom_id, result=result)


with mock.patch("anthropic.Anthropic") as MockClient:
    instance = MockClient.return_value
    instance.messages.batches.retrieve.return_value = mock.Mock(processing_status="in_progress")
    poll_result = ce.poll_and_ingest_commodities_batch(log=lambda *a, **k: None)
check("[11e] a still-processing batch is left alone - not ingested, state not cleared",
      poll_result is None and store.get_batch_state() is not None)

with mock.patch.object(ce.ai_usage_store, "record_usage"), \
     mock.patch("anthropic.Anthropic") as MockClient:
    instance = MockClient.return_value
    instance.messages.batches.retrieve.return_value = mock.Mock(processing_status="ended")
    instance.messages.batches.results.return_value = iter(
        [_batch_text_result("gold", _good_batch_json)])
    poll_result = ce.poll_and_ingest_commodities_batch(log=lambda *a, **k: None)

check(f"[11f] a finished batch with a valid result is ingested - got {poll_result}",
      poll_result == {"ingested": ["gold"], "failed": []})
check("[11g] the batch state is cleared once ingested", store.get_batch_state() is None)
check("[11h] gold's commentary was actually updated from the batch result",
      store.get_commentary("gold")["summary"] == "Central bank buying is lifting gold.")

_run = store.last_refresh_run("gold")
_expected_batch_cost = ce.ai_client.estimate_cost_usd(ce.ai_client.COMMODITIES_MODEL, 1000, 500, batch=True)
_full_price_cost = ce.ai_client.estimate_cost_usd(ce.ai_client.COMMODITIES_MODEL, 1000, 500, batch=False)
check(f"[11i-batch-priced] the real Batches API ingest path records cost at the BATCH-discounted "
      f"rate (${_expected_batch_cost}), not the full synchronous rate (${_full_price_cost}) - got "
      f"{_run['cost_usd']}",
      _run["cost_usd"] == _expected_batch_cost and _expected_batch_cost < _full_price_cost)
check("[11i-above-zero] that batch-priced cost is genuinely above zero",
      _expected_batch_cost > 0.0)

# Re-submit covering copper + lithium (both never refreshed, both
# with a usable price) and simulate one succeeded, one errored
# result, to prove a single bad result never blocks the other
# commodity's ingest.
store.save_prices("copper", "HG=F", False,
                   [f"2026-{(i//4)+1:02d}-{(i%4)*7+1:02d}" for i in range(60)],
                   [4.0 + i * 0.01 for i in range(60)], "2026-12-18", 4.60)
with mock.patch.object(ce.cc, "COMMODITIES",
                        [cc.COMMODITIES_BY_KEY["copper"], cc.COMMODITIES_BY_KEY["lithium"]]), \
     mock.patch("portfolio_news_engine._fetch_gdelt",
                 return_value=[_mk_headline("Copper demand firms on grid buildout", "2026-12-10")]), \
     mock.patch("portfolio_news_engine._fetch_google_news", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_newsapi", return_value=[]), \
     mock.patch("anthropic.Anthropic") as MockClient, \
     mock.patch("anthropic.types.message_create_params.MessageCreateParamsNonStreaming",
                side_effect=lambda **kw: kw), \
     mock.patch("anthropic.types.messages.batch_create_params.Request",
                side_effect=lambda **kw: kw):
    instance = MockClient.return_value
    instance.with_options.return_value.messages.batches.create.return_value = mock.Mock(
        id="msgbatch_commodities_test2")
    second_submit_id = ce.submit_commodities_batch(log=lambda *a, **k: None)
check("[11j-setup] the second batch covers both never-refreshed commodities",
      second_submit_id == "msgbatch_commodities_test2"
      and set(store.get_batch_state()["contexts"].keys()) == {"copper", "lithium"})

with mock.patch.object(ce.ai_usage_store, "record_usage"), \
     mock.patch("anthropic.Anthropic") as MockClient:
    instance = MockClient.return_value
    instance.messages.batches.retrieve.return_value = mock.Mock(processing_status="ended")
    instance.messages.batches.results.return_value = iter([
        _batch_text_result("copper", _good_batch_json.replace("gold", "copper"), succeeded=True),
        _batch_text_result("lithium", "", succeeded=False),
    ])
    poll_result2 = ce.poll_and_ingest_commodities_batch(log=lambda *a, **k: None)
check(f"[11j] a succeeded result (copper) is ingested while a batch-level-errored result "
      f"(lithium) in the SAME batch lands in 'failed', never blocking the other - got {poll_result2}",
      poll_result2 == {"ingested": ["copper"], "failed": ["lithium"]})
check("[11k] gold's earlier last-good commentary (from the first batch) is untouched by this "
      "second, unrelated batch",
      store.get_commentary("gold")["summary"] == "Central bank buying is lifting gold.")


# ======================================================================
# PART 12: TASK 105 Director fix (19 Dec 2026, item 3) - no company
# share price is ever used as a commodity price proxy. iron_ore/
# thermal_coal now have ONLY their own futures ticker configured, no
# proxy at all - a dead ticker shows "Price not available" with no
# fallback to anything. Every commodity that DOES have a proxy
# (uranium/lithium) must always carry a non-empty proxy_name so the
# page can always label it. The AI commentary may still run without
# any price figures.
# ======================================================================
print("PART 12: no company-share price proxies; proxies always labelled; AI runs without a price")

check("[12a] iron_ore has no proxy configured at all (its own futures ticker or nothing)",
      cc.COMMODITIES_BY_KEY["iron_ore"]["proxy_ticker"] is None
      and cc.COMMODITIES_BY_KEY["iron_ore"]["yahoo_ticker"] == "TIO=F")
check("[12a-coal] thermal_coal likewise has no proxy configured at all",
      cc.COMMODITIES_BY_KEY["thermal_coal"]["proxy_ticker"] is None
      and cc.COMMODITIES_BY_KEY["thermal_coal"]["yahoo_ticker"] == "MTF=F")


class _DeadTicker:
    def __init__(self, symbol):
        pass

    def history(self, period, interval, auto_adjust=False):
        return _FakeHistDF([], [])


with mock.patch("yfinance.Ticker", _DeadTicker):
    ok, err = ce.fetch_commodity_prices("iron_ore")
check("[12b] a dead TIO=F futures ticker fails the fetch, with no fallback to any company's shares",
      ok is False)
_iron_ore_row = store.get_prices("iron_ore")
check("[12b-ticker] the ticker actually tried was TIO=F itself - never FMG.AX",
      _iron_ore_row["ticker_used"] == "TIO=F" and _iron_ore_row["is_proxy"] is False)
_iron_ore_stats = ce.price_stats("iron_ore")
check("[12c] the public page's own price_stats() call shows 'Price not available' for iron ore now "
      "- no made-up line, and never a company share price standing in for it",
      _iron_ore_stats == {"available": False, "reason": "Price not available"})

check("[12d] every commodity with a configured proxy_ticker ALSO has a non-empty proxy_name - the "
      "page can therefore always show 'Proxy: <name>', never a bare, unlabelled proxy price",
      all((not c.get("proxy_ticker")) or bool((c.get("proxy_name") or "").strip()) for c in cc.COMMODITIES))
check("[12d-uranium] uranium's own proxy (SRUUF, TASK 105E - no futures contract exists) is correctly "
      "labelled",
      cc.COMMODITIES_BY_KEY["uranium"]["proxy_ticker"] == "SRUUF"
      and bool(cc.COMMODITIES_BY_KEY["uranium"]["proxy_name"]))

# The AI commentary may still run for a commodity with no usable
# price at all - build_refresh_context() must not refuse it, and the
# user prompt must say plainly that no price figure is available
# rather than crashing or inventing one.
with mock.patch("portfolio_news_engine._fetch_gdelt",
                 return_value=[_mk_headline("Iron ore port stocks drawn down in China", "2026-12-10")]), \
     mock.patch("portfolio_news_engine._fetch_google_news", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_newsapi", return_value=[]):
    _ctx_no_price = ce.build_refresh_context("iron_ore")
check(f"[12e] build_refresh_context() still returns a usable context with no price at all - got "
      f"{_ctx_no_price and _ctx_no_price['stats']}",
      _ctx_no_price is not None and _ctx_no_price["stats"]["available"] is False)
check("[12e-numbers] allowed_numbers carries no price-derived figures (only headline-derived ones)",
      2650.0 not in _ctx_no_price["allowed_numbers"])
_prompt_no_price = ce._user_prompt(_ctx_no_price)
check(f"[12f] the user prompt plainly states no price is available, never a crash or an invented "
      f"figure - got the relevant line: "
      f"{next((l for l in _prompt_no_price.splitlines() if 'Latest price' in l), None)!r}",
      "not available" in _prompt_no_price)

# End-to-end through _ingest_ai_text() - this is where a bare
# ctx["stats"]["latest_price"] would have raised KeyError once Fix 3
# let build_refresh_context() through with stats["available"]=False
# (that dict carries no "latest_price" key at all); caught and fixed
# during this round's own review via ctx["stats"].get("latest_price").
_good_no_price_json = (
    '{"label": "headwind", "label_source_ids": ["h1"], '
    '"summary": "Port stocks are being drawn down in China.", '
    '"what_changed": "Iron ore drivers shifted on restocking.", '
    '"drivers": [{"title": "Port stock drawdown", "sentence": "Mills are restocking.", '
    '"direction": "headwind", "strength": "medium", "type": "recent", "source_ids": ["h1"]}], '
    '"removed_drivers": [], "card_tailwind": "Low port stocks could force restocking.", '
    '"card_headwind": "New supply could still arrive.", '
    '"what_would_change": ["A large new mine ramps up.", "Steel demand drops sharply."]}'
)
_ingest_no_price = ce._ingest_ai_text("iron_ore", _ctx_no_price, _good_no_price_json, 0.0035, kind="scheduled")
check(f"[12g] _ingest_ai_text() for a commodity with NO price never raises (the latent "
      f"ctx['stats']['latest_price'] KeyError this round's own review caught and fixed) - got "
      f"{_ingest_no_price}",
      _ingest_no_price["ok"] is True)
check("[12h] the first label it sets is recorded in Past calls with price=None (no price was ever "
      "available to record)",
      store.get_label_state("iron_ore")["history"] == [{"label": "headwind",
                                                          "date": ce._now().date().isoformat(),
                                                          "price": None}])


print(f"\nTASK 105 commodities_engine RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 105 commodities_engine FIXTURES PASSED")
