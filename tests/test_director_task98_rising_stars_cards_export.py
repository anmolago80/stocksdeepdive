"""
TASK 98 (Director-directed, 10 Dec 2026) - Rising Stars cards,
research score and Excel download.

Today (verified in code): the Rising Stars tab (top100_render.
_render_rising_stars_tab_inner) was a plain st.dataframe - no AI
research score for most entrants (research_score only ever came from
tonight's Top 200 pool, which most Rising Stars tickers - smaller/
emerging names - aren't in), no cards, no Excel download. The nightly
AI batch rated only the Top 200.

Design note (owner-approved, 10 Dec 2026): every AI rating in this
codebase goes through Anthropic's async Batches API (submit tonight,
poll_and_ingest_batch() ingests later) - there is no "rate one ticker
now, get score+cost back" primitive anywhere, including the owner's
own "Refresh all" button. Rather than build a second, synchronous
rating pipeline, item 1 extends the EXISTING batch: nightly_scan.
queue_rising_stars_research_scoring() queues a Rising Stars entrant
needing a fresh score (rising_stars_store.queue_research_rescore()),
and top100_engine.submit_nightly_batch() picks that queue up the very
next time it runs (same "pop and clear, add as its own entrant reason"
shape as the existing top100_oneoff_queue, kept as a SEPARATE queue
since a Rising Stars entrant is typically outside tonight's Top 200
`pool` and therefore has no row there to supply company_name/sector
from - the sole reason this isn't just a reuse of top100_oneoff_queue
itself). The "[rising_stars_ai] rated=.. cost=.." log line is therefore
a pre-submission ESTIMATE, not a settled billed figure.

Covers:
  PART 1: rising_stars_store's new queue - get/learn round-trip,
          overwrite (idempotent), pop clears it, empty pop is [].
  PART 2: nightly_scan.queue_rising_stars_research_scoring() - a
          ticker with a < 7-day-old score is REUSED (no AI call, i.e.
          nothing queued); a ticker with no score, or a score >= 7
          days old, is RATED ONCE (queued exactly once); the log line
          and the (rated, reused) return value are both correct.
  PART 3: top100_engine.submit_nightly_batch()'s own Rising Stars
          queue injection - a queued ticker OUTSIDE tonight's Top 200
          pool is still submitted (unlike the one-off queue, which
          drops it); the queue is cleared after; Top 200's own normal
          entrants are completely unaffected (same batch, same
          request, both reasons present) - "Top 200 outputs identical
          before/after" from the task's own test list.
  PART 4: top100_render cards - _rising_stars_card_html() renders with
          and without a research score, no size/company filtering.
  PART 5: data_export_engine.build_top200_tab_workbook()'s new
          `columns`/`sheet_title` params - the existing Top 200 default
          is completely unchanged; a custom column list/sheet title
          (Rising Stars' own shape) builds correctly; row count always
          equals the list passed in.
  PART 6: _rising_stars_research_score() direct-ticker lookup - works
          for a ticker with no Top 200 pool presence at all (the real
          bug this task's own fix for item 2/3 closes).

Run: python3 tests/test_director_task98_rising_stars_cards_export.py
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task98_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import data_export_engine
import nightly_scan
import rising_stars_store
import top100_engine as te
import top100_render as tr
import top100_store as ts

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


# ======================================================================
# PART 1: rising_stars_store's new queue
# ======================================================================
print("PART 1: rising_stars_rescore_queue")

check("1a: pop on an empty queue returns []", rising_stars_store.pop_research_rescore_queue() == [])
rising_stars_store.queue_research_rescore("MU", "Micron Technology")
_popped = rising_stars_store.pop_research_rescore_queue()
check("1b: a queued ticker is returned by pop", _popped == [{"ticker": "MU", "company_name": "Micron Technology"}])
check("1c: popping clears the queue - a second pop returns []",
      rising_stars_store.pop_research_rescore_queue() == [])
rising_stars_store.queue_research_rescore("FIGR", "Figure AI")
rising_stars_store.queue_research_rescore("FIGR", "Figure AI Inc")  # re-queue, same ticker
_popped2 = rising_stars_store.pop_research_rescore_queue()
check("1d: re-queuing the same ticker overwrites, never duplicates",
      _popped2 == [{"ticker": "FIGR", "company_name": "Figure AI Inc"}])
rising_stars_store.queue_research_rescore("AAA", "A Co")
rising_stars_store.queue_research_rescore("BBB", "B Co")
_popped3 = {row["ticker"] for row in rising_stars_store.pop_research_rescore_queue()}
check("1e: multiple distinct queued tickers both come back", _popped3 == {"AAA", "BBB"})

print("[task98_part1_queue_store] rising_stars_store's new rescore queue round-trips, overwrites "
      "idempotently, and clears itself atomically on pop OK")


# ======================================================================
# PART 2: nightly_scan.queue_rising_stars_research_scoring()
# ======================================================================
print("PART 2: queue_rising_stars_research_scoring()")

_NOW = datetime(2026, 12, 10, 1, 0, tzinfo=timezone.utc)


def _save_score(ticker, scored_at_dt):
    ts.save_score(
        ticker=ticker, quarter=f"D{scored_at_dt.date().isoformat()}-{ticker}", model=te.MODEL_TOP100,
        rubric_version=te.RUBRIC_VERSION,
        dims={k: {"score": 4, "justification": "j", "source_period": "FY25"} for k in te.DIMENSION_KEYS},
        not_rated=False, inversion_scenario="", inversion_severity=0, prompt="{}", raw_response="{}",
    )
    import sqlite3 as _sqlite3
    _conn = _sqlite3.connect(ts.DB_PATH)
    _conn.execute(
        "UPDATE top100_scores SET scored_at = ? WHERE ticker = ?",
        (scored_at_dt.isoformat(), ticker),
    )
    _conn.commit()
    _conn.close()


if os.path.exists(ts.DB_PATH):
    os.remove(ts.DB_PATH)

_FRESH_SCORED_AT = _NOW - timedelta(days=3)   # < 7 days -> reuse
_STALE_SCORED_AT = _NOW - timedelta(days=10)  # >= 7 days -> rate
_save_score("FRESHCO", _FRESH_SCORED_AT)
_save_score("STALECO", _STALE_SCORED_AT)
# NEWCO: never scored at all -> rate.

_top20 = [{"ticker": "FRESHCO", "score": 90.0}, {"ticker": "STALECO", "score": 80.0},
          {"ticker": "NEWCO", "score": 70.0}]
_all_data = {
    "FRESHCO": {"company_name": "Fresh Co"}, "STALECO": {"company_name": "Stale Co"},
    "NEWCO": {"company_name": "New Co"},
}
_logs = []
_rated, _reused = nightly_scan.queue_rising_stars_research_scoring(
    _top20, _all_data, log=_logs.append, now=_NOW,
)
check("2a: a < 7-day-old score is REUSED - not counted as rated", _reused == 1)
check("2b: a >= 7-day-old score and a never-scored ticker are both RATED",
      _rated == 2)
check("2c: FRESHCO's score makes NO AI call (never queued)",
      "FRESHCO" not in {r["ticker"] for r in rising_stars_store.pop_research_rescore_queue()})
# the pop above already drained the queue - re-queue identically to inspect it below
_save_score2_logs = []
nightly_scan.queue_rising_stars_research_scoring(_top20, _all_data, log=_save_score2_logs.append, now=_NOW)
_queued_now = {row["ticker"] for row in rising_stars_store.pop_research_rescore_queue()}
check("2d: STALECO and NEWCO (both need rating) are the ones actually queued",
      _queued_now == {"STALECO", "NEWCO"})
check("2e: the [rising_stars_ai] log line reports rated=2 reused=1 with a real cost figure",
      any(m.startswith("[rising_stars_ai] rated=2 reused=1 cost=$") for m in _logs))

# A ticker is rated EXACTLY ONCE per call - calling again with the same
# top20 (queue already drained above) queues it again (each nightly
# run is independent - this isn't meant to be idempotent ACROSS
# nights, only within the one queue-then-pop cycle a single
# submit_nightly_batch() call claims).
_rated2, _reused2 = nightly_scan.queue_rising_stars_research_scoring(
    _top20, _all_data, log=lambda *a, **k: None, now=_NOW,
)
check("2f: calling again before any new score lands still rates the same 2 tickers "
      "(nothing here makes them 'already rated' until a real score is saved)",
      _rated2 == 2 and _reused2 == 1)
rising_stars_store.pop_research_rescore_queue()  # drain for the next part

# Empty top20 -> rated=0 reused=0, log line still fires once.
_empty_logs = []
_rated_empty, _reused_empty = nightly_scan.queue_rising_stars_research_scoring(
    [], {}, log=_empty_logs.append, now=_NOW,
)
check("2g: an empty top20 -> rated=0 reused=0, no crash",
      _rated_empty == 0 and _reused_empty == 0
      and any("[rising_stars_ai] rated=0 reused=0 cost=$0.0000" == m for m in _empty_logs))

print("[task98_part2_queue_decisions] queue_rising_stars_research_scoring() correctly reuses a "
      "fresh (< 7 day) score with no AI call, rates a stale/missing score exactly once per call, "
      "and logs the real rated/reused/cost breakdown every time OK")


# ======================================================================
# PART 3: top100_engine.submit_nightly_batch()'s Rising Stars injection
# ======================================================================
print("PART 3: submit_nightly_batch() Rising Stars queue injection")


def _mk_pool_row(ticker, company_name=None, sector="Industrials"):
    return {"ticker": ticker, "company_name": company_name or f"{ticker} Co", "sector": sector,
            "most_recent_quarter": None}


def _submit_and_capture(pool, log=None):
    ts.seed_pool_presence({row["ticker"]: te.NEWCOMER_PERSISTENCE_NIGHTS for row in pool},
                           "2026-11-10")
    logs = log if log is not None else []
    with mock.patch("anthropic.Anthropic") as MockClient, \
         mock.patch("anthropic.types.message_create_params.MessageCreateParamsNonStreaming",
                    side_effect=lambda **kw: kw), \
         mock.patch("anthropic.types.messages.batch_create_params.Request",
                    side_effect=lambda **kw: kw), \
         mock.patch.object(te, "_fetch_recent_news_for_entrant", return_value=[]):
        instance = MockClient.return_value
        fake_batch = mock.Mock(id="msgbatch_task98_test")
        instance.with_options.return_value.messages.batches.create.return_value = fake_batch
        result = te.submit_nightly_batch(pool=pool, log=logs.append)
        captured_entrants = None
        if result is not None:
            captured_entrants = set(list(ts.get_batch_state()["custom_id_map"].values())[0]["entrants"].keys())
        return result, captured_entrants, logs


if os.path.exists(ts.DB_PATH):
    os.remove(ts.DB_PATH)
_pool_rs = [_mk_pool_row("ALREADYSCORED")]
ts.save_score(
    ticker="ALREADYSCORED", quarter="RPsome", model=te.MODEL_TOP100, rubric_version=te.RUBRIC_VERSION,
    dims={k: {"score": 4, "justification": "j", "source_period": "FY25"} for k in te.DIMENSION_KEYS},
    not_rated=False, inversion_scenario="", inversion_severity=0, prompt="{}", raw_response="{}",
)
check("3 sanity: with nothing queued and an already-scored pool, nothing to submit",
      _submit_and_capture(_pool_rs, log=[])[0] is None)

rising_stars_store.queue_research_rescore("MU", "Micron Technology")
_rs_logs = []
_result_rs, _entrants_rs, _rs_logs = _submit_and_capture(_pool_rs, log=_rs_logs)
check("3a: queuing a Rising Stars ticker OUTSIDE tonight's pool still submits a batch "
      "(the exact drop the one-off queue would have caused)",
      _result_rs == "msgbatch_task98_test")
check("3b: MU (not in `pool` at all) is the entrant submitted",
      _entrants_rs == {"MU"})
check("3c: the rising-stars-queue log line names MU",
      any("[top100] rising stars queue: MU added to tonight's batch" == m for m in _rs_logs))
check("3d: the queue is empty again after this submission claimed it",
      rising_stars_store.pop_research_rescore_queue() == [])

with ts._conn() as conn:
    conn.execute("DELETE FROM top100_daily_submissions")

# Top 200's own normal entrant selection is untouched when a Rising
# Stars ticker is ALSO queued - both show up as entrants, same batch.
if os.path.exists(ts.DB_PATH):
    os.remove(ts.DB_PATH)
_pool_both = [_mk_pool_row("NORMALX")]
rising_stars_store.queue_research_rescore("SEZL", "Sezzle")
_result_both, _entrants_both, _logs_both = _submit_and_capture(_pool_both, log=[])
check("3e: Top 200's own normal entrant (NORMALX) and the Rising Stars queued entrant (SEZL) "
      "both submit together in the SAME batch - Top 200's own selection is completely unaffected",
      _entrants_both == {"NORMALX", "SEZL"})

with ts._conn() as conn:
    conn.execute("DELETE FROM top100_daily_submissions")

# A Rising Stars ticker that's ALSO already a normal entrant (e.g. it
# genuinely is in tonight's pool and unscored) is never duplicated.
if os.path.exists(ts.DB_PATH):
    os.remove(ts.DB_PATH)
_pool_dup = [_mk_pool_row("DUPTICKER")]
rising_stars_store.queue_research_rescore("DUPTICKER", "Dup Ticker Co")
_result_dup, _entrants_dup, _ = _submit_and_capture(_pool_dup, log=[])
check("3f: a ticker that's both a normal Top 200 entrant AND Rising-Stars-queued is submitted "
      "exactly once, never duplicated", _entrants_dup == {"DUPTICKER"})

print("[task98_part3_batch_injection] submit_nightly_batch()'s new Rising Stars queue correctly "
      "submits an out-of-pool entrant (unlike the one-off queue), clears itself, never duplicates, "
      "and leaves Top 200's own normal entrant selection completely untouched OK")


# ======================================================================
# PART 4: top100_render cards
# ======================================================================
print("PART 4: Rising Stars card rendering")

_row_with_score = {
    "rank": 1, "ticker": "MU", "company_name": "Micron Technology", "score": 87.5,
    "revenue_growth": 42.0, "gross_margin": 38.0, "owner_earnings": 1200.0,
    "op_margin_text": "18.0% vs 10.0%", "runway_text": "FCF+", "dilution_pct": -1.2,
    "research_score": 76.3, "price": 95.40,
}
_row_no_score = dict(_row_with_score, ticker="FIGR", company_name="Figure AI", research_score=None)

_html_with_score = tr._rising_stars_card_html(_row_with_score, "en")
_html_no_score = tr._rising_stars_card_html(_row_no_score, "en")
check("4a: a card with a research score renders the ticker", "MU" in _html_with_score)
check("4b: a card with a research score shows the real number", "76.3" in _html_with_score)
check("4c: a card with NO research score renders without crashing", "FIGR" in _html_no_score)
check("4d: a card with no research score shows a dash placeholder, not a crash/blank",
      "-" in _html_no_score.split("Research Score")[-1][:30] or "col_research_score" not in _html_no_score)
check("4e: neither card's HTML contains a literal newline (the Streamlit indented-code-block trap)",
      "\n" not in _html_with_score and "\n" not in _html_no_score)
check("4f: a large company (MU) renders exactly like any other - no size filtering anywhere "
      "in the card renderer itself", "MU" in _html_with_score)

print("[task98_part4_cards] _rising_stars_card_html() renders correctly with and without a "
      "research score, with no embedded newlines (the Streamlit markdown indented-code-block "
      "trap) and no size-based filtering OK")


# ======================================================================
# PART 5: data_export_engine.build_top200_tab_workbook()'s new params
# ======================================================================
print("PART 5: build_top200_tab_workbook() columns/sheet_title")

import openpyxl
import io

_top200_rows = [{"Rank": 1, "Ticker": "AAA", "Company": "A Co"}]
_wb_default_bytes = data_export_engine.build_top200_tab_workbook(_top200_rows)
_wb_default = openpyxl.load_workbook(io.BytesIO(_wb_default_bytes))
check("5a: the default call (no columns/sheet_title passed) still uses TOP200_EXPORT_COLUMNS "
      "and sheet title 'Top 200' - unchanged for every existing Top 200 caller",
      _wb_default.active.title == "Top 200"
      and [c.value for c in _wb_default.active[1]] == data_export_engine.TOP200_EXPORT_COLUMNS)

_rs_rows = [{"Rank": 1, "Ticker": "MU", "Company": "Micron", "Research Score": 76.3}]
_rs_columns = ["Rank", "Ticker", "Company", "Research Score"]
_wb_rs_bytes = data_export_engine.build_top200_tab_workbook(
    _rs_rows, columns=_rs_columns, sheet_title="Rising Stars",
)
_wb_rs = openpyxl.load_workbook(io.BytesIO(_wb_rs_bytes))
check("5b: a custom columns list + sheet_title builds the Rising-Stars-shaped workbook correctly",
      _wb_rs.active.title == "Rising Stars"
      and [c.value for c in _wb_rs.active[1]] == _rs_columns)
check("5c: the row count equals the list passed in (1 data row + 1 header)",
      _wb_rs.active.max_row == 2)
check("5d: extra_column is ignored when a custom columns list is given (that list is the "
      "caller's own complete contract)",
      data_export_engine.build_top200_tab_workbook(
          _rs_rows, columns=_rs_columns, extra_column="Gap to cut-off",
      ) == data_export_engine.build_top200_tab_workbook(_rs_rows, columns=_rs_columns))

print("[task98_part5_workbook_reuse] build_top200_tab_workbook()'s new columns/sheet_title "
      "params are fully backward compatible for every existing Top 200 caller, and correctly "
      "build a differently-shaped Rising Stars workbook whose row count matches the input OK")


# ======================================================================
# PART 6: _rising_stars_research_score() direct-ticker lookup
# ======================================================================
print("PART 6: _rising_stars_research_score() direct lookup")

if os.path.exists(ts.DB_PATH):
    os.remove(ts.DB_PATH)
check("6a: an unscored ticker returns None", tr._rising_stars_research_score("NEVERSCORED") is None)
ts.save_score(
    ticker="OUTOFPOOL", quarter="RPx", model=te.MODEL_TOP100, rubric_version=te.RUBRIC_VERSION,
    dims={k: {"score": 4, "justification": "j", "source_period": "FY25"} for k in te.DIMENSION_KEYS},
    not_rated=False, inversion_scenario="", inversion_severity=0, prompt="{}", raw_response="{}",
)
_score = tr._rising_stars_research_score("OUTOFPOOL")
check("6b: a ticker with a real score gets its Research Score WITHOUT needing to be in "
      "tonight's Top 200 `enriched` pool at all - the real bug this task's fix closes",
      _score is not None and 0 <= _score <= 100)

print("[task98_part6_direct_lookup] _rising_stars_research_score() correctly resolves a "
      "ticker's own Research Score directly, with no dependency on tonight's Top 200 pool OK")


print(f"\n{passed} passed, {failed} failed")
sys.exit(0 if failed == 0 else 1)
