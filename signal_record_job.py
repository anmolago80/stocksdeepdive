"""
signal_record_job.py

TASK 121A (Director-directed, urgent, 27 Dec 2026, PARTs A1/A2/A5/A8)
- the nightly orchestrator: one call per scan night that writes every
  company's full signal_record row (A1), follows ex-members with a
  price-only row for 12 months (A2), captures each tracked market's
  own benchmark index close (A1), and enforces the retention/size
  guardrails (A5). Called from scheduler_engine.py's own nightly
  sequence, AFTER top100_engine.run_nightly() - see this module's own
  docstring note below for why that's the safe point, not any
  earlier job.

Market index tickers (A1's own "list the tickers used" instruction -
greenfield choices, since NONE of these except the two already-used
ASX/US ones existed anywhere in this codebase before this task; the
owner should confirm each one resolves on Yahoo before relying on
this feature - this sandbox has no outbound network access to verify
a live quote):
  Australia        ^AXJO   (ASX 200 - already used elsewhere, TASK
                            121A reuses it rather than picking a
                            second ticker for the same market)
  USA               ^GSPC   (S&P 500 - same reuse as above)
  United Kingdom    ^FTSE   (FTSE 100)
  Canada            ^GSPTSE (S&P/TSX Composite)
  Europe            ^STOXX  (STOXX Europe 600)
  Japan             ^N225   (Nikkei 225 - TOPIX was considered but has
                             no single reliable Yahoo ticker across
                             this codebase's own research; Nikkei 225
                             is the one the spec names first)
"Mixed"/"Foreign US-listed" have no index ticker yet - same KNOWN
SCOPE GAP as signal_record_engine.py's own per-company market
tagging (neither is a peer_context.market_for() country bucket).
"""

import concurrent.futures
import time

import yfinance as yf

import signal_record_engine as sre
import signal_record_store as srs
import volume_monitor

# A5's own two hard numbers, named here so a test can assert against
# them without re-typing the literal.
NIGHTLY_COMPANY_CAP = 1000
SIZE_ALERT_BYTES = 500 * 1024 * 1024  # 500 MB

INDEX_TICKERS = {
    "Australia": "^AXJO",
    "USA": "^GSPC",
    "United Kingdom": "^FTSE",
    "Canada": "^GSPTSE",
    "Europe": "^STOXX",
    "Japan": "^N225",
}


def _fetch_index_close(index_ticker, log=print):
    """Best-effort last close for one index - same fail-open contract
    as fundamentals_data.get_live_price() (None on any failure, never
    raises, never blocks the rest of the night's work)."""
    try:
        price = yf.Ticker(index_ticker).fast_info.get("last_price")
        return float(price) if price is not None else None
    except Exception as e:
        log(f"[signal_record_job] index close fetch failed for {index_ticker}: {e}")
        return None


def capture_index_closes(date, log=print):
    """A1's own "store each market's index close each day" - one
    yfinance call per tracked market (6 calls total, not per-
    company), independent of how many companies that market has
    tonight. Returns {market: close_or_None}."""
    out = {}
    for market, index_ticker in INDEX_TICKERS.items():
        close = _fetch_index_close(index_ticker, log=log)
        srs.save_index_close(date, market, index_ticker, close)
        out[market] = close
    return out


def run_nightly_signal_record(date, log=print):
    """TASK 121A A1/A2/A8's own nightly entry point - called once per
    scan day, AFTER top100_engine.run_nightly() has finished for the
    night (so the pool this reads via signal_record_engine.build_
    nightly_lookups() is tonight's real, final selection - never a
    stale one from an earlier run). Safe to call again for the same
    `date` (idempotent - every underlying save is an upsert, per A1's
    own instruction).

    Returns {"full_rows": int, "price_only_rows": int, "index_closes":
    {market: close}, "missing_tabs": [field_name, ...]} for the admin
    Nightly jobs table row (A8) - "missing_tabs" is every missing_
    reason key that appeared on at least one row tonight, so the
    admin table can show AT A GLANCE which tab/score was still
    pending when this job ran (never a per-ticker breakdown - that's
    what A7's own Signal history table is for)."""
    log(f"[signal_record] building tonight's ({date}) signal record")
    lookups = sre.build_nightly_lookups(log=log)
    shown = sre.tonight_shown_tickers(lookups)

    alert = None
    if len(shown) > NIGHTLY_COMPANY_CAP:
        alert = (f"signal record: {len(shown)} companies shown tonight exceeds the "
                 f"{NIGHTLY_COMPANY_CAP} hard cap - saving NOTHING for {date} (A5's own "
                 f"'if exceeded, save nothing extra and raise an alert')")
        log(f"[signal_record] ALERT: {alert}")
        return {"full_rows": 0, "price_only_rows": 0, "index_closes": {},
                "missing_tabs": [], "alert": alert}

    log(f"[signal_record] fetching estimate revisions for {len(shown)} ticker(s) (PART A3)")
    estimate_revisions = sre.fetch_estimate_revisions_parallel(shown, log=log)

    # TASK 141 (Director-directed, owner-approved, 1 Jan 2027) item 2
    # - ONE bounded parallel live-price fetch for the whole set of
    # tickers whose pool_rows entry AND own tab entry both lack a
    # price, computed BEFORE the per-ticker loop below (never inside
    # build_signal_row() itself - that stays a pure function).
    needing_fallback = sre.tickers_needing_price_fallback(shown, lookups)
    price_fallback = sre.fetch_fallback_prices_parallel(needing_fallback, log=log) if needing_fallback else {}

    missing_tabs = set()
    price_source_counts = {"pool": 0, "tab_entry": 0, "fallback": 0, "none": 0}
    for ticker in shown:
        fields = sre.build_signal_row(ticker, lookups, estimate_revisions=estimate_revisions,
                                       price_fallback=price_fallback)
        market = sre.market_for_ticker(ticker)
        srs.save_signal_record(date, ticker, market, "full", fields)
        srs.mark_full_row_tonight(ticker, date)
        if fields.get("missing_reason"):
            missing_tabs.update(fields["missing_reason"].keys())
        price_source_counts[fields.get("price_source") or "none"] += 1
    log(f"[signal_record] {len(shown)} full row(s) saved for {date}")
    log(f"[signal_record] price source: pool {price_source_counts['pool']}, "
        f"tab entry {price_source_counts['tab_entry']}, fallback {price_source_counts['fallback']}, "
        f"none {price_source_counts['none']}")

    # A2: ex-members still inside their own 12-month follow-up window,
    # that aren't ALSO getting a full row tonight (a returning member
    # is handled entirely by the "full" branch above - mark_full_row_
    # tonight() already restarted its own tracking window).
    ex_members = srs.ex_members_due_for_price_only(date, exclude_tickers=shown)
    price_only_saved = 0
    for ticker in ex_members:
        try:
            import fundamentals_data
            price = fundamentals_data.get_live_price(ticker)
        except Exception as e:
            log(f"[signal_record] ex-member price lookup failed for {ticker}: {e}")
            price = None
        prior = srs.get_signal_history(ticker, limit=1)
        currency = prior[0].get("currency") if prior else None
        srs.save_signal_record(date, ticker, sre.market_for_ticker(ticker), "price_only",
                                {"price": price, "currency": currency,
                                 "missing_reason": {"price": "price lookup failed tonight"}
                                 if price is None else None})
        price_only_saved += 1
    if ex_members:
        log(f"[signal_record] {price_only_saved} ex-member price-only row(s) saved for {date}")

    index_closes = capture_index_closes(date, log=log)

    # A5's own two size guardrails - checked AFTER tonight's writes
    # (the size that matters is the size AFTER this run), never
    # blocking a save (unlike the 1,000-company cap above, which IS
    # a pre-write refusal - the spec draws that distinction itself:
    # "hard cap... if exceeded, save nothing extra" vs "alert if the
    # record exceeds 500 MB or the volume reaches 70% full", a report-
    # only condition).
    size_bytes = srs.estimated_table_size_bytes()
    if size_bytes > SIZE_ALERT_BYTES:
        alert = (f"signal record tables are {size_bytes / (1024 * 1024):.0f} MB, over the "
                 f"500 MB alert threshold")
        log(f"[signal_record] ALERT: {alert}")
    usage = volume_monitor.disk_usage()
    if usage and usage["pct_used"] >= volume_monitor.EARLY_WARNING_THRESHOLD_PCT:
        vol_alert = f"volume is {usage['pct_used']:.1f}% full (>= {volume_monitor.EARLY_WARNING_THRESHOLD_PCT:.0f}%)"
        log(f"[signal_record] ALERT: {vol_alert}")
        alert = f"{alert}; {vol_alert}" if alert else vol_alert

    return {
        "full_rows": len(shown),
        "price_only_rows": price_only_saved,
        "index_closes": index_closes,
        "missing_tabs": sorted(missing_tabs),
        "size_bytes": size_bytes,
        "alert": alert,
    }


def _fetch_daily_prices(ticker, log=print):
    """[(date_str, close), ...] ascending - the real historical daily
    close series a cohort's own return/drawdown math needs (A4).
    period="max" (same convention as currency_risk_engine.py's own FX
    history fetch) so a 12-month-old cohort_date is always covered,
    unlike app.get_price_history()'s own 6-month window. Best-effort:
    [] on any failure, never raises (the caller's own compute_cohort_
    result() already treats missing coverage as "not enough data
    yet", never a guess)."""
    try:
        hist = yf.Ticker(ticker).history(period="max", interval="1d")
        if hist is None or hist.empty or "Close" not in hist.columns:
            return []
        return [(ts.strftime("%Y-%m-%d"), float(close))
                for ts, close in hist["Close"].items() if close == close]  # == self: skip NaN
    except Exception as e:
        log(f"[signal_record] daily price history fetch failed for {ticker}: {e}")
        return []


# Same bounded-worker/shared-deadline shape as signal_record_engine's
# own fetch_estimate_revisions_parallel() (TASK 122/124 PART C's
# architecture) - a serial per-ticker yfinance loop over up to the
# A5 1,000-company cap would risk the exact kind of job timeout
# TASK 124 PART C fixed for the commodities nightly job.
MAX_COHORT_PRICE_FETCH_WORKERS = 12
COHORT_PRICE_FETCH_DEADLINE_SECONDS = 300


def run_monthly_cohort_job(today, log=print):
    """TASK 121A2 PART A4's own nightly entry point - for each window
    in signal_record_engine.COHORT_WINDOW_MONTHS (1/3/6/12), looks
    back to the cohort_date whose window finishes AS OF `today`, and
    computes+saves every one of that night's tickers' own cohort
    result (signal_record_engine.compute_cohort_result()) - once per
    (cohort_date, window_months, ticker), never recomputed once saved
    (checked via already-saved tickers for that exact combo, so a
    ticker whose price history simply wasn't available yet gets
    retried on a LATER call rather than being skipped forever).

    Safe to call every night (idempotent, same convention as every
    other job in this module) - a combo with nothing new to compute
    is a fast no-op (one store read, no yfinance calls). Every
    ticker's own price history is fetched through ONE shared bounded
    pool/deadline across every window, not a fresh budget per window."""
    pending_items = []  # [(cohort_date, window_months, ticker, full_row, market), ...]
    skipped_existing = 0
    for window_months in sre.COHORT_WINDOW_MONTHS:
        cohort_date = sre._add_months(today, -window_months)
        tickers = srs.tickers_with_full_row(cohort_date)
        if not tickers:
            continue
        already_done = {
            r["ticker"] for r in srs.cohort_results(window_months=window_months, since_date=cohort_date)
            if r["cohort_date"] == cohort_date
        }
        for ticker in tickers:
            if ticker in already_done:
                skipped_existing += 1
                continue
            full_row = srs.get_signal_record(cohort_date, ticker)
            if not full_row or full_row.get("row_type") != "full":
                continue
            pending_items.append((cohort_date, window_months, ticker, full_row, full_row.get("market")))

    if not pending_items:
        return {"saved": 0, "skipped_existing": skipped_existing, "not_enough_data": 0}
    log(f"[signal_record] monthly cohort job: {len(pending_items)} (cohort_date, window, "
        f"ticker) combo(s) to compute")

    unique_tickers = list(dict.fromkeys(item[2] for item in pending_items))
    deadline = time.monotonic() + COHORT_PRICE_FETCH_DEADLINE_SECONDS
    daily_prices_by_ticker = {}
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=MAX_COHORT_PRICE_FETCH_WORKERS)
    try:
        futures = {}
        for ticker in unique_tickers:
            if time.monotonic() > deadline:
                log(f"[signal_record] cohort price-fetch deadline reached - "
                    f"{len(unique_tickers) - len(futures)} ticker(s) left with no price data this run")
                break
            futures[pool.submit(_fetch_daily_prices, ticker, log)] = ticker
        for future in concurrent.futures.as_completed(futures):
            ticker = futures[future]
            try:
                daily_prices_by_ticker[ticker] = future.result()
            except Exception as e:
                log(f"[signal_record] cohort price-fetch worker failed for {ticker}: {e}")
                daily_prices_by_ticker[ticker] = []
    finally:
        pool.shutdown(wait=False)

    saved = 0
    not_enough_data = 0
    index_cache = {}
    for cohort_date, window_months, ticker, full_row, market in pending_items:
        daily_prices = daily_prices_by_ticker.get(ticker, [])
        cache_key = (market, cohort_date, window_months)
        if cache_key not in index_cache:
            end_date = sre._add_months(cohort_date, window_months)
            index_cache[cache_key] = srs.index_close_series(market, cohort_date, end_date) if market else []
        result = sre.compute_cohort_result(
            cohort_date, window_months, ticker, market, full_row,
            daily_prices, index_cache[cache_key],
        )
        if result is None:
            not_enough_data += 1
            continue
        srs.save_cohort_result(
            cohort_date, window_months, ticker, market,
            result["signals"], result["signal_count"], result["return_pct"],
            result["index_return_pct"], result["worst_drawdown_pct"],
        )
        saved += 1
    log(f"[signal_record] monthly cohort job: {saved} saved, "
        f"{skipped_existing} already done, {not_enough_data} not enough data yet")
    return {"saved": saved, "skipped_existing": skipped_existing, "not_enough_data": not_enough_data}
