"""
signal_scorecard_job.py

TASK 121D (Director-directed, owner-approved, 30 Dec 2026) - the
nightly orchestrator for the Signal scorecard. Called from scheduler_
engine.py's own nightly sequence, RIGHT AFTER signal_record_job.run_
nightly_signal_record() has finished for the night (same calling
convention as signal_record_job.run_monthly_cohort_job() - it reads
tonight's OWN freshly-written signal_record rows, never re-derives
them) - see scheduler_engine.py's own job-ordering comment for why
this must come after, never before or independently scheduled.

Each call:
  1. Finds tonight's new Top 200 entrants (tickers with a tonight
     "full" signal_record row that don't already have a scorecard
     position) and creates ONE position each, capturing entry price/
     signals from tonight's OWN signal_record row - never re-fetched,
     never guessed.
  2. For every position that ALREADY exists (new ones included),
     appends tonight's price. The common case costs ZERO extra
     network calls: tonight's signal_record row (a "full" row for a
     current member, or signal_record's own 12-month ex-member
     "price_only" follow-up row) already carries tonight's price.
     Only a position whose OWN signal_record presence has ALSO lapsed
     (its ex-member follow-up window closed, more than 12 months
     since it last appeared) falls back to a direct fundamentals_
     data.get_live_price() call - the same fail-open, best-effort
     price lookup signal_record_job.py's own ex-member branch uses.
  3. Updates every position's own still_in_top200 flag from tonight's
     shown set.
  4. Copies tonight's market index closes (already fetched by
     signal_record_job.capture_index_closes(), called moments earlier
     in the SAME nightly sequence) into this feature's own 10-year-
     retention index table - zero extra network calls, since signal_
     record_store.get_index_close() already has tonight's value.

Idempotent and safe to call again for the same `date` (every
underlying save is an upsert) - same convention as every other nightly
job in this codebase.

TASK 133 PART A1 (Director-directed, owner-approved, 31 Dec 2026) -
run_nightly_scorecard_update() no longer processes just the ONE date
it's called with. It catches up on EVERY signal_record date not yet
processed, from the earliest saved night (28 Dec 2026, the first
night signal_record itself has data) through the date it's called
with, in chronological order - so a ticker shown in the Top 200 on
the very first saved night gets entry_date 28 Dec (its own real first
night) rather than whatever night this job first happened to run.
signal_scorecard_store.get/set_last_processed_date() tracks progress
so a restart or a missed night is caught up automatically on the next
call, never reprocessing an already-done night and never skipping one.
"""

import concurrent.futures
import time

import signal_record_job as srj
import signal_record_store as srs
import signal_scorecard_engine as sse
import signal_scorecard_store as sss

# Same bounded-worker/shared-deadline shape as signal_record_job.py's
# own run_monthly_cohort_job() - the fallback direct-price-fetch path
# is expected to be rare (only positions whose OWN 12-month ex-member
# follow-up has ALSO lapsed), so this budget is deliberately small.
MAX_FALLBACK_PRICE_FETCH_WORKERS = 8
FALLBACK_PRICE_FETCH_DEADLINE_SECONDS = 120


def _fallback_price(ticker, log=print):
    try:
        import fundamentals_data
        price = fundamentals_data.get_live_price(ticker)
        return float(price) if price is not None else None
    except Exception as e:
        log(f"[signal_scorecard] fallback price lookup failed for {ticker}: {e}")
        return None


def create_new_positions(date, log=print):
    """Part 1 - returns the number of NEW positions created tonight."""
    shown = set(srs.tickers_with_full_row(date))
    existing = set(sss.all_position_tickers())
    new_tickers = sorted(shown - existing)
    created = 0
    for ticker in new_tickers:
        row = srs.get_signal_record(date, ticker)
        if not row or row.get("price") is None:
            # Fails open - no row, or a row with no price yet tonight
            # (missing_reason already explains why) - never opens a
            # position with a guessed entry price. Retried the next
            # night this ticker shows up with a full row and a price.
            log(f"[signal_scorecard] {ticker} shown tonight but has no usable price yet - "
                f"position not opened, will retry on a later night")
            continue
        signals = sse.compute_entry_signals(row)
        was_created = sss.create_position_if_new(
            ticker=ticker, entry_date=date, entry_price=row["price"],
            entry_currency=row.get("currency"), entry_market=row.get("market"),
            entry_top20_tabs=row.get("top20_tabs"),
            entry_estimate_revision_direction=row.get("estimate_revision_direction"),
            signals=signals,
        )
        if was_created:
            created += 1
            # The entry price lives in BOTH the position row (entry_price,
            # never overwritten) AND the price series (so the period-
            # return math's own price_series() lookup has a data point
            # to start from on this exact entry date - without this, the
            # earliest price_series() row for a brand-new position would
            # be one scan-night AFTER entry, and every period-return
            # calculation would find no price at or before entry_date).
            sss.append_price(ticker, date, row["price"])
    if created:
        log(f"[signal_scorecard] {created} new position(s) opened for {date}")
    return created


def update_prices_and_membership(date, log=print):
    """Parts 2+3 - appends tonight's price for every position (the
    common case reusing tonight's own signal_record row for free,
    falling back to a direct fetch only when that's unavailable) and
    refreshes still_in_top200. Returns {"priced_from_record", "priced_
    from_fallback", "no_price", "still_in", "dropped_out"}."""
    shown = set(srs.tickers_with_full_row(date))
    positions = sss.all_positions()
    priced_from_record = 0
    needs_fallback = []
    for pos in positions:
        ticker = pos["ticker"]
        if sss.latest_price_date(ticker) == date:
            priced_from_record += 1  # already appended tonight (idempotent re-run)
            continue
        row = srs.get_signal_record(date, ticker)
        price = row.get("price") if row else None
        if price is not None:
            sss.append_price(ticker, date, price)
            priced_from_record += 1
        else:
            needs_fallback.append(ticker)

    priced_from_fallback = 0
    no_price = 0
    if needs_fallback:
        deadline = time.monotonic() + FALLBACK_PRICE_FETCH_DEADLINE_SECONDS
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=MAX_FALLBACK_PRICE_FETCH_WORKERS)
        try:
            futures = {}
            for ticker in needs_fallback:
                if time.monotonic() > deadline:
                    log(f"[signal_scorecard] fallback price-fetch deadline reached - "
                        f"{len(needs_fallback) - len(futures)} ticker(s) left unpriced tonight")
                    break
                futures[pool.submit(_fallback_price, ticker, log)] = ticker
            for future in concurrent.futures.as_completed(futures):
                ticker = futures[future]
                try:
                    price = future.result()
                except Exception as e:
                    log(f"[signal_scorecard] fallback price-fetch worker failed for {ticker}: {e}")
                    price = None
                if price is not None:
                    sss.append_price(ticker, date, price)
                    priced_from_fallback += 1
                else:
                    no_price += 1
        finally:
            pool.shutdown(wait=False)

    still_in = 0
    dropped_out = 0
    for pos in positions:
        ticker = pos["ticker"]
        is_still_in = ticker in shown
        sss.update_still_in_top200(ticker, is_still_in, date)
        if is_still_in:
            still_in += 1
        else:
            dropped_out += 1

    if positions:
        log(f"[signal_scorecard] priced {priced_from_record} from tonight's signal record, "
            f"{priced_from_fallback} via fallback fetch, {no_price} unpriced tonight; "
            f"{still_in} still in Top 200, {dropped_out} dropped out")
    return {"priced_from_record": priced_from_record, "priced_from_fallback": priced_from_fallback,
            "no_price": no_price, "still_in": still_in, "dropped_out": dropped_out}


def copy_index_prices(date, log=print):
    """Part 4 - copies tonight's already-fetched index closes
    (signal_record_job.capture_index_closes(), called moments earlier
    in the SAME nightly sequence) into this feature's own 10-year
    table. Zero extra network calls."""
    copied = 0
    for market in srj.INDEX_TICKERS:
        close = srs.get_index_close(date, market)
        if close is not None:
            sss.append_index_price(market, date, close)
            copied += 1
    return copied


def _dates_to_catch_up(date, log=print):
    """TASK 133 PART A1 - every signal_record date not yet processed
    by the scorecard, up to and including `date`, in ascending order.
    Starts from the earliest saved night the very first time this
    job ever runs (last_processed_date is None); otherwise starts
    strictly after the last processed date, so nothing is reprocessed."""
    last_processed = sss.get_last_processed_date()
    if last_processed is None:
        candidates = srs.distinct_full_row_dates()
    else:
        candidates = [d for d in srs.distinct_full_row_dates(since_date=last_processed)
                      if d > last_processed]
    due = [d for d in candidates if d <= date]
    skipped_future = len(candidates) - len(due)
    if skipped_future:
        log(f"[signal_scorecard] {skipped_future} signal_record date(s) after {date} "
            f"found but not yet due - will be caught up on a later run")
    return due


def run_nightly_scorecard_update(date, log=print):
    """The job's own single entry point - see this module's own
    docstring for the exact catch-up sequence. Processes every not-
    yet-processed signal_record date up to and including `date`, in
    order, marking each one done (signal_scorecard_store.set_last_
    processed_date()) only after its own 4-part update fully
    succeeds. Returns a combined dict (summed across every date
    processed this call) for the admin Nightly jobs table row."""
    due_dates = _dates_to_catch_up(date, log=log)
    if not due_dates:
        log(f"[signal_scorecard] nothing to catch up for {date} - already up to date")
        return {"dates_processed": 0, "new_positions": 0, "index_prices_copied": 0,
                "priced_from_record": 0, "priced_from_fallback": 0, "no_price": 0,
                "still_in": 0, "dropped_out": 0}

    totals = {"dates_processed": 0, "new_positions": 0, "index_prices_copied": 0,
              "priced_from_record": 0, "priced_from_fallback": 0, "no_price": 0,
              "still_in": 0, "dropped_out": 0}
    for d in due_dates:
        log(f"[signal_scorecard] running nightly scorecard update for {d} "
            f"(catching up to {date})" if d != date else
            f"[signal_scorecard] running nightly scorecard update for {d}")
        new_positions = create_new_positions(d, log=log)
        price_stats = update_prices_and_membership(d, log=log)
        index_prices_copied = copy_index_prices(d, log=log)
        totals["dates_processed"] += 1
        totals["new_positions"] += new_positions
        totals["index_prices_copied"] += index_prices_copied
        for k, v in price_stats.items():
            totals[k] += v
        # Marked done only AFTER this date's own update fully succeeded -
        # a crash mid-catch-up resumes from this exact date next time,
        # never silently skipping it.
        sss.set_last_processed_date(d)
    return totals
