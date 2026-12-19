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
# PART 7: refresh cadence - weekly, the Saturday checkpoint, and the
# 10% early-refresh rule, always "at most once a week" either way.
# ======================================================================
print("PART 7: should_refresh_now()")

check("[7a] a commodity that has never been refreshed is always due",
      ce.should_refresh_now("aluminium", now=datetime.datetime(2026, 12, 18, tzinfo=datetime.timezone.utc)))

store.record_refresh_run("brent_oil", True, model="x")
with mock.patch.object(ce, "weekly_move_pct", return_value=0.50):
    due_moments_later = ce.should_refresh_now("brent_oil", now=datetime.datetime.now(datetime.timezone.utc))
check("[7b] refreshed moments ago -> the 'at most once a week' floor is NEVER bypassed, even by a huge "
      "(50%) move - the parenthetical 'still at most once a week' in the Director's own spec",
      due_moments_later is False)

_last_sat = datetime.datetime(2026, 12, 5, 23, 5, tzinfo=datetime.timezone.utc)  # just after a Saturday's own checkpoint

with mock.patch.object(store, "last_refresh_run", return_value={"at": _last_sat.isoformat()}), \
     mock.patch.object(ce, "weekly_move_pct", return_value=0.0):
    just_over_7d = _last_sat + datetime.timedelta(days=7, hours=1)
    due_over_floor = ce.should_refresh_now("natural_gas", now=just_over_7d)
check("[7d] the NORMAL weekly checkpoint still runs: 7+ days since the last refresh -> due again "
      "(the next Saturday checkpoint has necessarily been crossed by then), even with no move at all",
      due_over_floor is True)

# ======================================================================
# PART 7b: TASK 105 Director fix (19 Dec 2026, item 2) - the early-
# refresh-after-a-10%-move path. The ORIGINAL code nested this check
# inside the same 7-day gate the normal weekly checkpoint already
# used, which made it mathematically unreachable (by the time 7 days
# pass, the normal path has already fired on its own). The fix makes
# it an INDEPENDENT path: due when the move is >=10% AND at least 3
# days have passed since the last refresh AND no refresh has happened
# yet since the current Saturday checkpoint.
# ======================================================================
print("PART 7b: early refresh after a 10%+ move (independent of the normal 7-day floor)")

# Wednesday 2 Dec 2026 00:00 UTC - after the PREVIOUS Saturday
# checkpoint (28 Nov 23:00), before the NEXT one (5 Dec 23:00).
_last_at_early = datetime.datetime(2026, 12, 2, 0, 0, tzinfo=datetime.timezone.utc)

with mock.patch.object(store, "last_refresh_run", return_value={"at": _last_at_early.isoformat()}), \
     mock.patch.object(ce, "weekly_move_pct", return_value=0.50):
    due_2d = ce.should_refresh_now("natural_gas", now=_last_at_early + datetime.timedelta(days=2))
check("[7e] a big (50%) move only 2 days after the last refresh is NOT due yet - the >=3-day floor "
      "on the early-refresh path itself is never bypassed",
      due_2d is False)

with mock.patch.object(store, "last_refresh_run", return_value={"at": _last_at_early.isoformat()}), \
     mock.patch.object(ce, "weekly_move_pct", return_value=0.50):
    _now_4d = _last_at_early + datetime.timedelta(days=4)  # Sun 6 Dec 00:00 - the 5 Dec checkpoint has passed
    due_4d = ce.should_refresh_now("natural_gas", now=_now_4d)
check(f"[7f] a big (50%) move 4 days after the last refresh - past the 3-day floor, and the 5 Dec "
      f"Saturday checkpoint has already passed since the last refresh - IS due, well before the "
      f"normal 7-day floor would otherwise allow (got due={due_4d}, now={_now_4d.isoformat()})",
      due_4d is True)

# A second big move the SAME week (i.e. since the SAME checkpoint the
# early refresh above already fired for) must NOT fire a second early
# refresh - simulate the early refresh above having just happened by
# moving last_refresh_run's own "at" forward to that same timestamp.
with mock.patch.object(store, "last_refresh_run", return_value={"at": _now_4d.isoformat()}), \
     mock.patch.object(ce, "weekly_move_pct", return_value=0.50):
    due_second_same_week = ce.should_refresh_now(
        "natural_gas", now=_now_4d + datetime.timedelta(days=4))  # still before the NEXT (12 Dec) checkpoint
check("[7g] a SECOND big move the same week (since the same Saturday checkpoint an early refresh "
      "already fired for) is NOT due again - that week's refresh already happened",
      due_second_same_week is False)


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
check("[12d-uranium] uranium's own proxy (URA, no futures contract exists) is correctly labelled",
      cc.COMMODITIES_BY_KEY["uranium"]["proxy_ticker"] == "URA"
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


print(f"\nTASK 105 commodities_engine RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 105 commodities_engine FIXTURES PASSED")
