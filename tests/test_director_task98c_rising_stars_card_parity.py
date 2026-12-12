"""
TASK 98c (Director-directed, 12 Dec 2026) - Rising Stars look should
match the rest of Top 200.

Verified from owner video 12 Dec 10:41 + code: Rising Stars cards
(_rising_stars_card_html) were a small custom card, NOT the Top 200
card TASK 98 asked to reuse - rated companies (MU 49.4, PAF.AX 51.5)
showed only the bare number; missing scores showed "Research Score:
nan" (the ternary's own check was `is not None`, but the value coming
back through _rising_stars_dataframe()'s pandas DataFrame was a real
float NaN, not None - pandas silently coerces a None in a numeric
column to NaN at DataFrame-construction time).

Fix:
  a. A RATED entrant's card now ALSO shows the SAME dimension-chip
     grid/verdict lines (_score_chip_html()/_inversion_line_html()/
     _competitive_landscape_html()/_headwind_line_html()) and the SAME
     "why here" tap-expand justification panel a Top 200 rated row
     shows for the SAME ticker - reusing those functions directly
     (each takes only score_row/lang, no Top-200-only fields).
  b. Rated entrants render first (Rising Stars rank order, skipping
     over any waiting ticker's rank position in place); a WAITING
     section underneath (companies never scored, or explicitly
     not_rated) reuses the Top 200 page's own not-rated/waiting
     STYLING and expander/caption LABEL convention, with the one
     Rising-Stars-specific reason "Scoring pending".
  c. Days-in-list/date-joined comes from a NEW rising_stars_
     membership_history table (ticker, run_date), kept 90 days -
     rising_stars_saved_run itself only keeps the latest 2 runs, not
     enough history for this. Same walk-backward-through-consecutive-
     dates streak algorithm top100_store.current_streak_start_dates()
     already uses for the Top 200 "Recently added" badge, applied to
     this table's own dates instead.
  d. No "nan" anywhere - cards (fixed by reading score_row directly,
     bypassing the DataFrame's own None->NaN coercion entirely for the
     card path), table/Excel (an explicit pd.notna() guard in
     _rising_stars_export_row()).

Tests: NaN never shown as "nan" anywhere; rated card has the same
research fields (dimension chips, verdict lines) as a Top 200 card for
the same ticker; days-in-list/date-joined come from the new history
table; rated-first ordering with waiting entrants skipped in place;
all-scored -> no waiting section; table/Excel unchanged except
nan -> blank.

Run: python3 tests/test_director_task98c_rising_stars_card_parity.py
"""
import html
import os
import re
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task98c_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import pandas as pd

import db_backup_engine as dbe
import rising_stars_store as rss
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


def _mk_dims(score=4):
    return {k: {"score": score, "justification": f"j-{k}", "source_period": "FY25"} for k in te.DIMENSION_KEYS}


def _save_score(ticker, not_rated=False, dims=None):
    ts.save_score(
        ticker=ticker, quarter=f"D2026-12-10-{ticker}", model=te.MODEL_TOP100,
        rubric_version=te.RUBRIC_VERSION, dims=dims or _mk_dims(),
        not_rated=not_rated, inversion_scenario="", inversion_severity=0,
        prompt="{}", raw_response="{}",
    )


_save_score("RATED1")
_save_score("RATED2")
_save_score("NOTRATED1", not_rated=True)
# WAIT1: never scored at all.

_SAVED_ROWS = [
    {"rank": 1, "ticker": "RATED1", "company_name": "Rated One", "score": 90.0,
     "revenue_growth": 30.0, "gross_margin": 50.0, "owner_earnings": 10.0,
     "op_margin_value": {"operating_margin_now": 0.1, "operating_margin_past": 0.05},
     "runway_value": {"fcf": 100.0, "runway_years": None}, "dilution_pct": -1.0},
    {"rank": 2, "ticker": "WAIT1", "company_name": "Waiting One", "score": 85.0,
     "revenue_growth": 25.0, "gross_margin": 40.0, "owner_earnings": 5.0,
     "op_margin_value": None, "runway_value": None, "dilution_pct": None},
    {"rank": 3, "ticker": "NOTRATED1", "company_name": "Not Rated One", "score": 82.0,
     "revenue_growth": 22.0, "gross_margin": 38.0, "owner_earnings": 4.0,
     "op_margin_value": None, "runway_value": None, "dilution_pct": None},
    {"rank": 4, "ticker": "RATED2", "company_name": "Rated Two", "score": 80.0,
     "revenue_growth": 20.0, "gross_margin": 35.0, "owner_earnings": 2.0,
     "op_margin_value": None, "runway_value": None, "dilution_pct": None},
]


def _run_cards(saved_rows, lang="en"):
    """Drives _render_rising_stars_cards() against a real _rising_
    stars_dataframe() (reading real score_row data via a fully-mocked
    `st`) - returns (markdown_calls, caption_calls, expander_headings)."""
    df = tr._rising_stars_dataframe(saved_rows, enriched=[], lang=lang)
    markdown_calls, caption_calls, expander_headings = [], [], []
    with mock.patch.object(tr, "st") as fake_st:
        fake_st.markdown.side_effect = lambda s, **k: markdown_calls.append(s)
        fake_st.caption.side_effect = lambda s, **k: caption_calls.append(s)

        def _expander(heading, expanded=False):
            expander_headings.append(heading)
            cm = mock.MagicMock()
            cm.__enter__ = mock.Mock(return_value=cm)
            cm.__exit__ = mock.Mock(return_value=False)
            return cm

        fake_st.expander.side_effect = _expander
        tr._render_rising_stars_cards(df, lang)
    return markdown_calls, caption_calls, expander_headings


# ======================================================================
# PART 1: rated-first ordering, waiting entrants skipped in place.
# ======================================================================
_markdown_1, _caption_1, _expanders_1 = _run_cards(_SAVED_ROWS)
_card_htmls_1 = [m for m in _markdown_1 if "border:1px solid #2a3f63" in m]
check("[1a] exactly 2 cards rendered (RATED1, RATED2) - WAIT1/NOTRATED1 never get a card",
      len(_card_htmls_1) == 2)
check("[1b] RATED1's card (rank 1) renders BEFORE RATED2's (rank 4) - rank order preserved, "
      "with WAIT1 (rank 2) and NOTRATED1 (rank 3) simply skipped in place",
      _card_htmls_1[0].find("RATED1") != -1 and _card_htmls_1[1].find("RATED2") != -1
      and _markdown_1.index(_card_htmls_1[0]) < _markdown_1.index(_card_htmls_1[1]))
check("[1c] neither rated card's HTML contains a literal 'nan' (word-boundary match - "
      "e.g. 'dominant'/'financial' legitimately contain the substring 'nan' and must not "
      "false-positive this check)",
      not re.search(r"\bnan\b", _card_htmls_1[0].lower())
      and not re.search(r"\bnan\b", _card_htmls_1[1].lower()))
print("[task98c_1_rated_first_ordering] rated entrants render first, in rank order, with "
      "waiting/not-rated entrants skipped in place (never shown as blank/broken cards) OK")


# ======================================================================
# PART 2: waiting section - both WAIT1 (never scored) and NOTRATED1
# (explicitly not_rated) appear, reason is always "Scoring pending".
# ======================================================================
_waiting_heading = tr._t("rising_stars_not_yet_scored_heading", "en")
check("[2a] the waiting section's own expander heading was rendered",
      _waiting_heading in _expanders_1)
_waiting_html_1 = "".join(m for m in _markdown_1 if "border:1px solid #2a3f63" not in m
                           and ("WAIT1" in m or "NOTRATED1" in m))
check("[2b] WAIT1 (never scored) appears in the waiting section",
      "WAIT1" in _waiting_html_1)
check("[2c] NOTRATED1 (explicitly not_rated) ALSO appears in the waiting section - Rising "
      "Stars has just the one reason, not Top 200's richer not_rated/failed split",
      "NOTRATED1" in _waiting_html_1)
check("[2d] both waiting rows show 'Scoring pending', never any other reason text",
      _waiting_html_1.count(tr._t("rising_stars_scoring_pending", "en")) == 2)
check("[2e] no literal 'nan' anywhere in the waiting section either (word-boundary match)",
      not re.search(r"\bnan\b", _waiting_html_1.lower()))
print("[task98c_2_waiting_section] both never-scored and explicitly-not_rated entrants land "
      "in the waiting section with the single 'Scoring pending' reason, no literal 'nan' OK")


# ======================================================================
# PART 3: rated card has the SAME research fields (dimension chips,
# verdict lines) as a Top 200 card for the SAME ticker.
# ======================================================================
_rated1_score_row = ts.latest_score_for_ticker("RATED1", te.MODEL_TOP100)
_expected_chip = tr._score_chip_html(
    te.DIMENSION_KEYS[0], (_rated1_score_row["dims"].get(te.DIMENSION_KEYS[0]) or {}).get("score"),
    _rated1_score_row["dims"].get(te.DIMENSION_KEYS[0]), "en",
)
check("[3a] the Rising Stars card's HTML contains the EXACT same dimension-chip HTML "
      "_score_chip_html() would produce for a Top 200 row with this same score_row",
      _expected_chip in _card_htmls_1[0])
_expected_inversion = tr._inversion_line_html(_rated1_score_row, "en")
check("[3b] the card's HTML contains the exact same inversion-line HTML a Top 200 card "
      "would show for this score_row (byte-identical verdict text)",
      _expected_inversion == "" or _expected_inversion in _card_htmls_1[0])
_expected_headwind = tr._headwind_line_html(_rated1_score_row, "en")
check("[3c] ...and the exact same headwind-line HTML",
      _expected_headwind == "" or _expected_headwind in _card_htmls_1[0])
check("[3d] the card shows ALL 10 dimension chips, not a subset",
      sum(1 for key in te.DIMENSION_KEYS if html.escape(tr._t(f"dim_{key}", "en")) in _card_htmls_1[0])
      == len(te.DIMENSION_KEYS))

_expander_count_rated1 = sum(1 for h in _expanders_1 if h.startswith("RATED1"))
check("[3e] RATED1 gets its own 'why here' justification expander (same as a Top 200 "
      "rated row)", _expander_count_rated1 == 1)
_just_markdowns = [m for m in _markdown_1 if "j-" in m]
check("[3f] the expander's own markdown calls carry each dimension's real justification "
      "text (the j-<dimension> fixture value)", len(_just_markdowns) >= len(te.DIMENSION_KEYS))
print("[task98c_3_card_parity] a Rising Stars rated card shows the identical dimension-chip "
      "grid, verdict lines, and justification expander a Top 200 rated card shows for the "
      "exact same score_row - genuine component reuse, not a re-derived copy OK")


# ======================================================================
# PART 4: all-scored -> no waiting section at all.
# ======================================================================
_all_rated_rows = [r for r in _SAVED_ROWS if r["ticker"] in ("RATED1", "RATED2")]
_markdown_4, _caption_4, _expanders_4 = _run_cards(_all_rated_rows)
check("[4a] with every entrant rated, the waiting section's own heading is NEVER rendered",
      _waiting_heading not in _expanders_4)
check("[4b] ...nor its caption", tr._t("rising_stars_not_yet_scored_caption", "en") not in _caption_4)
print("[task98c_4_all_scored_no_section] when every Rising Stars entrant is rated, the "
      "waiting section renders nothing at all - not even an empty expander OK")


# ======================================================================
# PART 5: days-in-list / date-joined from the new membership-history
# table - a genuinely NEW mechanism (rising_stars_saved_run itself only
# keeps the latest 2 runs).
# ======================================================================
for _d in ("2026-12-06", "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10"):
    rss.record_membership(["WAIT1", "RATED1"], _d)
# A gap for NOTRATED1 (present, then absent, then present again) -
# only the UNBROKEN tail counts.
rss.record_membership(["NOTRATED1"], "2026-12-08")
rss.record_membership(["NOTRATED1"], "2026-12-10")

_days_map = rss.days_in_list_map(["WAIT1", "NOTRATED1", "NEVERSEEN"])
check("[5a] WAIT1 present on 5 consecutive recorded nights -> days_in_list == 5",
      _days_map["WAIT1"][0] == 5 and _days_map["WAIT1"][1] == "2026-12-06")
check("[5b] NOTRATED1's gap on 12-09 breaks the streak - only the latest unbroken run (just "
      "12-10) counts, not the earlier 12-08 appearance",
      _days_map["NOTRATED1"][0] == 1 and _days_map["NOTRATED1"][1] == "2026-12-10")
check("[5c] a ticker never recorded at all is simply absent from the map",
      "NEVERSEEN" not in _days_map)

_markdown_5, _caption_5, _expanders_5 = _run_cards(_SAVED_ROWS)
_waiting_html_5 = "".join(m for m in _markdown_5 if "border:1px solid #2a3f63" not in m
                           and ("WAIT1" in m or "NOTRATED1" in m))
check("[5d] WAIT1's own waiting row shows its real days-in-list (5) and date-joined "
      "(2026-12-06), pulled from the new history table",
      tr._t("rising_stars_days_in_list", "en", days=5) in _waiting_html_5
      and "2026-12-06" in _waiting_html_5)
print("[task98c_5_days_in_list_history] days-in-list/date-joined for a waiting entrant come "
      "from the new rising_stars_membership_history table, with the same walk-backward-"
      "through-consecutive-dates streak rule the Top 200 badge uses - a genuine gap correctly "
      "breaks the streak OK")


# ======================================================================
# PART 6: record_membership() is idempotent and prunes >90-day-old rows.
# ======================================================================
with rss._conn() as _conn:
    _conn.execute("DELETE FROM rising_stars_membership_history")
rss.record_membership(["IDEMP"], "2026-12-10")
rss.record_membership(["IDEMP"], "2026-12-10")
with rss._conn() as _conn:
    _count = _conn.execute(
        "SELECT COUNT(*) FROM rising_stars_membership_history WHERE ticker='IDEMP'"
    ).fetchone()[0]
check("[6a] calling record_membership() twice for the same (ticker, run_date) never "
      "duplicates the row", _count == 1)

rss.record_membership(["OLDROW"], "2026-01-01")
rss.record_membership(["FRESH"], "2026-12-10")
with rss._conn() as _conn:
    _old_still_there = _conn.execute(
        "SELECT COUNT(*) FROM rising_stars_membership_history WHERE ticker='OLDROW'"
    ).fetchone()[0]
check("[6b] a row older than the 90-day retention window relative to a FRESH write is pruned",
      _old_still_there == 0)
print("[task98c_6_membership_history_store] record_membership() is idempotent per (ticker, "
      "run_date) and prunes anything older than the 90-day retention window on every write OK")


# ======================================================================
# PART 7: Excel/table NaN -> blank.
# ======================================================================
_row_nan = {"ticker": "NANCO", "company_name": "Nan Co", "score": 70.0,
            "revenue_growth": 10.0, "gross_margin": 20.0, "owner_earnings": 1.0,
            "op_margin_text": "", "runway_text": "", "dilution_pct": None,
            "research_score": float("nan"), "price": 10.0}
_export_nan = tr._rising_stars_export_row(1, _row_nan)
check("[7a] _rising_stars_export_row() converts a float NaN research_score to None - "
      "never a literal NaN cell", _export_nan["Research Score"] is None)
_row_real = dict(_row_nan, ticker="REALCO", research_score=55.5)
_export_real = tr._rising_stars_export_row(2, _row_real)
check("[7b] a genuine real research_score passes through unchanged",
      _export_real["Research Score"] == 55.5)
_row_none = dict(_row_nan, ticker="NONECO", research_score=None)
_export_none = tr._rising_stars_export_row(3, _row_none)
check("[7c] a plain None research_score (never went through a DataFrame) also stays None",
      _export_none["Research Score"] is None)
print("[task98c_7_excel_nan_fix] _rising_stars_export_row() never writes a literal NaN into "
      "the Research Score cell - NaN and None both become a real blank OK")


# ======================================================================
# PART 8: db_backup_engine classification.
# ======================================================================
check("[8a] rising_stars_membership_history is classified in REBUILDABLE_TABLES, same as "
      "every other Rising Stars table",
      "rising_stars_membership_history" in dbe.REBUILDABLE_TABLES)
print("[task98c_8_db_backup_classification] the new table is classified in REBUILDABLE_TABLES "
      "alongside the other Rising Stars tables OK")


# ======================================================================
# PART 9: table/Excel row data unchanged apart from the NaN fix - the
# on-screen st.dataframe/_rising_stars_dataframe() shape itself is
# completely untouched by this task.
# ======================================================================
_df_unchanged = tr._rising_stars_dataframe(_SAVED_ROWS, enriched=[], lang="en")
check("[9a] _rising_stars_dataframe() still returns one row per saved_row - every entrant "
      "(rated AND waiting) still appears in the table/Excel, unlike the cards",
      len(_df_unchanged) == len(_SAVED_ROWS))
check("[9b] the table/Excel-facing dataframe's own columns are completely unchanged",
      list(_df_unchanged.columns) == [
          "rank", "ticker", "company_name", "score", "revenue_growth", "gross_margin",
          "owner_earnings", "op_margin_text", "runway_text", "dilution_pct",
          "research_score", "price",
      ])
print("[task98c_9_table_excel_unchanged] the table/Excel's own row shape is byte-identical to "
      "before this task - only the cards split rated vs waiting OK")


print(f"\nTASK 98c RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 98c (RISING STARS CARD PARITY) FIXTURES PASSED")
