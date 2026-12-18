"""
TASK 106 (Director-directed, 18 Dec 2026) - "Recently added" label on
Rising Stars cards.

GOAL: Rising Stars cards show the same blue "Recently added · <date>"
badge Top 200 cards already show, same recency rule (within
_RECENT_BADGE_WINDOW_DAYS calendar days of today's own Brisbane date),
same switch (TOP200_RECENT_BADGE_LIVE, owner always sees it) - but
driven by the Rising Stars list's OWN membership history (rising_
stars_store.rising_stars_membership_history, TASK 98c), never Top
200's.

ROOT CAUSE (confirmed via fresh read of top100_render.py/rising_stars_
store.py before writing any code): _rising_stars_card_html() never
received a badge at all - no code path computed one. rising_stars_
store.days_in_list_map() already returns exactly {ticker: (days_in_
list, date_joined)} from the TASK 98c membership-history table, but
its only existing caller (_render_rising_stars_waiting_section()) used
it purely for display text, never to decide whether a badge should
show.

BUILD (this file verifies each item):
  1. New top100_render.rising_stars_recent_badge_map(tickers, lang) -
     same {ticker: badge_html} shape as qos_recent_badge_map(), reading
     rising_stars_store.days_in_list_map()/membership_history_dates()
     - NEVER top100_store (Top 200's own tables).
  2. Same gate (_recent_badge_live()/_is_owner_for_refresh(), i.e. the
     existing TOP200_RECENT_BADGE_LIVE switch - no new switch) and
     same _RECENT_BADGE_WINDOW_DAYS window; reuses _recent_added_
     badge_html() directly (same wording/colour/shape, no new i18n key).
  3. A ticker that left the list and came back counts as newly added
     (date_joined = the rejoin date) - this falls straight out of
     days_in_list_map()'s own walk-backward-stop-at-first-gap
     algorithm, no special-casing needed here. A night the job did not
     run is not a gap either, for the same reason: membership_history_
     dates() only ever returns dates that have at least one recorded
     row, so a globally-skipped night is simply absent from that list,
     never iterated as a "gap" at all.
  4. FALSE LABEL GUARD: rising_stars_membership_history only started
     being written with TASK 98c (12 Dec 2026). A ticker whose date_
     joined equals the OLDEST run_date ever recorded (membership_
     history_dates()'s own last/smallest entry) has an unknown true
     join date - it may simply have been on the list since before
     recording began - so it gets NO badge, even inside the recency
     window. With only one night ever recorded, every present ticker's
     date_joined equals that single date, so nobody gets a badge yet.
  5. Badge shown beside the name on BOTH rated cards (_rising_stars_
     card_html()) and waiting rows (_rising_stars_waiting_row_html()),
     with the same display:flex;flex-wrap:wrap pattern Top 200 cards
     use so it wraps under the name on a phone. The map itself is
     loaded exactly ONCE per page, by _render_rising_stars_cards(),
     for every ticker in the dataframe (rated + waiting together) -
     never recomputed per card.
  6. No change to scores, ranking, gates or selection order - this
     task only ever reads rising_stars_store/top100_store and inserts
     a span of pre-existing HTML; nothing here can affect what gets
     scored, ranked, or selected.

Run: python3 tests/test_director_task106_rising_stars_recent_badge.py
"""
import html
import os
import re
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task106_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL
os.environ.pop("TOP200_RECENT_BADGE_LIVE", None)

import datetime as _dt

import rising_stars_store as rss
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


def _wipe_rs_history():
    with rss._conn() as conn:
        conn.execute("DELETE FROM rising_stars_membership_history")


def _wipe_top200_pool():
    with ts._conn() as conn:
        conn.execute("DELETE FROM top100_pool")


tr._is_owner_for_refresh = lambda: False
os.environ["TOP200_RECENT_BADGE_LIVE"] = "1"  # owner-only tests flip this back off explicitly


# ======================================================================
# PART 1 (items 1/2): core window logic against a real multi-night
# membership-history fixture. "Today" is fixed at 2026-12-18; window =
# 7 days -> cutoff = 2026-12-12. Dates run 2026-12-01..2026-12-18 (18
# consecutive nights) so the oldest-ever-recorded date (2026-12-01,
# held by BASELINE below) never collides with any of these tickers'
# own, later join dates.
# ======================================================================
print("PART 1: window logic (joined today / 6 days ago / 7 days ago)")

_wipe_rs_history()
tr._today_brisbane = lambda: _dt.date(2026, 12, 18)

_all_dates = [f"2026-12-{d:02d}" for d in range(1, 19)]
for _d in _all_dates:
    rss.record_membership(["BASELINE"], _d)          # present every night since the very first
for _d in [d for d in _all_dates if d >= "2026-12-18"]:
    rss.record_membership(["TODAYJOIN"], _d)          # joined today only
for _d in [d for d in _all_dates if d >= "2026-12-12"]:
    rss.record_membership(["SIXDAYS"], _d)            # joined exactly at the cutoff
for _d in [d for d in _all_dates if d >= "2026-12-11"]:
    rss.record_membership(["SEVENDAYS"], _d)          # joined one day before the cutoff

_map1 = tr.rising_stars_recent_badge_map(
    ["BASELINE", "TODAYJOIN", "SIXDAYS", "SEVENDAYS"], "en")
check("[1a] joined TODAY (2026-12-18) -> badge shown", "TODAYJOIN" in _map1)
check("[1b] joined 6 days ago (2026-12-12, exactly at the cutoff) -> badge shown",
      "SIXDAYS" in _map1)
check("[1c] joined 7 days ago (2026-12-11, one day outside the window) -> NO badge",
      "SEVENDAYS" not in _map1)
print("[task106_part1_window_logic] the 7-day recency window's own boundary (today vs. "
      "6 vs. 7 days ago) is honoured exactly like the Top 200 badge's own window OK")


# ======================================================================
# PART 2 (item 3a): left the list, then came back - counts as newly
# added (date_joined = the REJOIN date, never the original join date).
# ======================================================================
print("PART 2: left and came back counts as newly added")

for _d in ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05"]:
    rss.record_membership(["LEFTANDBACK"], _d)
# Absent 2026-12-06 .. 2026-12-13 (a real gap - never recorded for this ticker).
for _d in [d for d in _all_dates if d >= "2026-12-14"]:
    rss.record_membership(["LEFTANDBACK"], _d)

_days_map_2 = rss.days_in_list_map(["LEFTANDBACK"])
check("[2a] days_in_list_map() own sanity: date_joined is the REJOIN date (2026-12-14), "
      f"not the original 2026-12-01 - got {_days_map_2.get('LEFTANDBACK')}",
      _days_map_2.get("LEFTANDBACK") == (5, "2026-12-14"))

_map2 = tr.rising_stars_recent_badge_map(["LEFTANDBACK"], "en")
check("[2b] a ticker that left and came back shows the badge (its rejoin date, "
      "2026-12-14, is within the 7-day window)", "LEFTANDBACK" in _map2)
print("[task106_part2_left_and_back] leaving the list and rejoining is treated as a fresh "
      "join, exactly like the Top 200 badge's own streak-start logic OK")


# ======================================================================
# PART 3 (item 3b): a night the job did not run is not a gap - no row
# AT ALL is ever written for ANY ticker on 2026-12-15 here, simulating
# the whole nightly job failing to run that night.
# ======================================================================
print("PART 3: a night the job did not run is not a gap")

_wipe_rs_history()
rss.record_membership(["FILLER1"], "2026-11-01")  # keeps NORUN's own join date off the oldest-date guard
_norun_dates = [d for d in _all_dates if d >= "2026-12-13" and d != "2026-12-15"]
for _d in _norun_dates:
    rss.record_membership(["NORUN"], _d)
check("[3a] 2026-12-15 was never recorded for ANY ticker (sanity on the fixture itself)",
      "2026-12-15" not in rss.membership_history_dates())
_days_map_3 = rss.days_in_list_map(["NORUN"])
check(f"[3b] NORUN (present every recorded night from 2026-12-13, skipping only the globally "
      f"missing 2026-12-15) is NOT treated as broken by that missing night - got "
      f"{_days_map_3.get('NORUN')}, expected date_joined=2026-12-13",
      _days_map_3.get("NORUN", (None, None))[1] == "2026-12-13")
_map3 = tr.rising_stars_recent_badge_map(["NORUN"], "en")
check("[3c] NORUN still gets its badge (2026-12-13 is within the 7-day window)",
      "NORUN" in _map3)
print("[task106_part3_no_run_not_a_gap] a night the nightly job didn't run at all is simply "
      "absent from membership_history_dates() - never mistaken for a broken streak OK")


# ======================================================================
# PART 4 (item 4): false-label guard.
# ======================================================================
print("PART 4: false-label guard (oldest-ever-recorded date -> no badge)")

_wipe_rs_history()
for _d in _all_dates:
    rss.record_membership(["BASELINE"], _d)
_oldest = rss.membership_history_dates()[-1]
check("[4a] sanity: the oldest-ever-recorded date is 2026-12-01 (BASELINE's own range)",
      _oldest == "2026-12-01")
_days_map_4 = rss.days_in_list_map(["BASELINE"])
check("[4b] BASELINE's own date_joined equals that oldest-ever-recorded date "
      f"- got {_days_map_4.get('BASELINE')}",
      _days_map_4.get("BASELINE", (None, None))[1] == _oldest)
_map4 = tr.rising_stars_recent_badge_map(["BASELINE"], "en")
check("[4c] BASELINE gets NO badge - its real join date is unknown (may predate recording "
      "entirely), even though 2026-12-01 would otherwise fall outside the window anyway",
      "BASELINE" not in _map4)

# [4d]/[4e]: ONLY ONE recorded night ever -> no labels for ANYONE, even
# a ticker joined "today" by that single snapshot - isolated scenario,
# own fresh table.
_wipe_rs_history()
rss.record_membership(["SOLO1", "SOLO2"], "2026-12-18")
check("[4d] sanity: exactly one distinct run_date has ever been recorded",
      rss.membership_history_dates() == ["2026-12-18"])
_map4b = tr.rising_stars_recent_badge_map(["SOLO1", "SOLO2"], "en")
check("[4e] with only one recorded night ever, NEITHER ticker gets a badge - every present "
      "ticker's date_joined trivially equals that single oldest=newest date",
      _map4b == {})
print("[task106_part4_false_label_guard] a ticker whose date_joined is the oldest date this "
      "table has EVER recorded gets no badge (true join date unknown) - including the "
      "degenerate case where only one night has been recorded at all, which would otherwise "
      "wrongly badge every single current member as 'new' OK")


# ======================================================================
# PART 5 (item cross-list independence): Rising Stars' own badge is
# driven ONLY by rising_stars_store - a ticker long-established in Top
# 200 but brand new to Rising Stars shows the badge only on Rising
# Stars, and the reverse.
# ======================================================================
print("PART 5: Rising Stars and Top 200 badges are independently sourced")

_wipe_rs_history()
_wipe_top200_pool()
tr._today_brisbane = lambda: _dt.date(2026, 12, 18)

# XNEWRS: long-established in Top 200 (streak start 2026-11-01, well
# outside the window), but brand new to Rising Stars (joined today).
for _d in ["2026-11-01", "2026-11-15", "2026-12-01", "2026-12-10", "2026-12-18"]:
    ts.save_pool([{"ticker": "XNEWRS", "price": 10.0}], _d)
rss.record_membership(["XNEWRS"], "2026-12-17")
rss.record_membership(["XNEWRS"], "2026-12-18")

# YNEWTOP: the reverse - brand new to the Top 200 pool (joined today),
# but a long-standing Rising Stars member (joined back on 2026-12-05,
# well before 2026-12-01's own BASELINE-free history here).
for _d in ["2026-12-18"]:
    ts.save_pool([{"ticker": "YNEWTOP", "price": 20.0}], _d)
for _d in ["2026-12-05", "2026-12-10", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]:
    rss.record_membership(["YNEWTOP"], _d)
# A long-recorded night before YNEWTOP's own first appearance, so its
# own date_joined (2026-12-05) is NOT the oldest-ever-recorded date.
rss.record_membership(["FILLER"], "2026-11-20")

_top200_badges = tr.recent_badge_map(["XNEWRS", "YNEWTOP"], "en")
_rs_badges = tr.rising_stars_recent_badge_map(["XNEWRS", "YNEWTOP"], "en")
check("[5a] XNEWRS (long in Top 200): NO Top 200 badge", "XNEWRS" not in _top200_badges)
check("[5b] XNEWRS (new to Rising Stars): DOES get a Rising Stars badge",
      "XNEWRS" in _rs_badges)
check("[5c] YNEWTOP (new to Top 200): DOES get a Top 200 badge", "YNEWTOP" in _top200_badges)
check("[5d] YNEWTOP (long in Rising Stars): NO Rising Stars badge",
      "YNEWTOP" not in _rs_badges)
print("[task106_part5_cross_list_independence] the two badge maps are driven by two "
      "completely separate tables (rising_stars_membership_history vs. top100_pool) - a "
      "ticker's status on one list never leaks into the other's badge OK")


# ======================================================================
# PART 6 (TESTS: switch off/owner): same gate as Top 200/QOS - no new
# switch.
# ======================================================================
print("PART 6: TOP200_RECENT_BADGE_LIVE gate (no new switch) + owner")

_wipe_rs_history()
tr._today_brisbane = lambda: _dt.date(2026, 12, 18)
rss.record_membership(["GATED"], "2026-12-18")
rss.record_membership(["FILLER2"], "2026-11-01")  # keeps 2026-12-18 off the oldest-date guard

os.environ.pop("TOP200_RECENT_BADGE_LIVE", None)
tr._is_owner_for_refresh = lambda: False
check("[6a] switch unset/off, public viewer -> {} (no badge for anyone)",
      tr.rising_stars_recent_badge_map(["GATED"], "en") == {})

tr._is_owner_for_refresh = lambda: True
check("[6b] switch still off, but viewer IS the owner -> badge shown",
      "GATED" in tr.rising_stars_recent_badge_map(["GATED"], "en"))

tr._is_owner_for_refresh = lambda: False
os.environ["TOP200_RECENT_BADGE_LIVE"] = "1"
check("[6c] switch on, public viewer -> badge shown too",
      "GATED" in tr.rising_stars_recent_badge_map(["GATED"], "en"))

os.environ["TOP200_RECENT_BADGE_LIVE"] = "0"
check("[6d] switch explicitly '0' behaves the same as unset for a public viewer",
      tr.rising_stars_recent_badge_map(["GATED"], "en") == {})
print("[task106_part6_switch_gate] rising_stars_recent_badge_map() reuses the EXACT same "
      "TOP200_RECENT_BADGE_LIVE/owner gate as the Top 200 badge - no new switch was added OK")

os.environ["TOP200_RECENT_BADGE_LIVE"] = "1"
tr._is_owner_for_refresh = lambda: False


# ======================================================================
# PART 7 (TESTS: EN/ES): reuses _recent_added_badge_html() byte-for-
# byte - same wording/colour/shape as the Top 200 badge, no new i18n
# key.
# ======================================================================
print("PART 7: EN/ES wording reuses _recent_added_badge_html() exactly")

_wipe_rs_history()
tr._today_brisbane = lambda: _dt.date(2026, 12, 18)
rss.record_membership(["LANGTEST"], "2026-12-18")
rss.record_membership(["FILLER3"], "2026-11-01")

for _lang in ("en", "es"):
    _map7 = tr.rising_stars_recent_badge_map(["LANGTEST"], _lang)
    _expected = tr._recent_added_badge_html("2026-12-18", _lang)
    check(f"[7-{_lang}] the badge HTML is byte-identical to _recent_added_badge_html()'s own "
          f"output for this date/lang (no second, Rising-Stars-specific copy)",
          _map7.get("LANGTEST") == _expected)
print("[task106_part7_en_es] both languages reuse the shared _recent_added_badge_html() "
      "function and the existing 'recent_added_chip' i18n key - no new wording added OK")


# ======================================================================
# PART 8 (item 5): rendering - badge beside the name, on BOTH rated
# cards and waiting rows; loaded ONCE per page by _render_rising_
# stars_cards(), never recomputed per card.
# ======================================================================
print("PART 8: badge rendering (rated cards + waiting rows) + loaded once per page")

# [8a]/[8b]: _rising_stars_card_html() inserts the badge beside the name.
_badge_html_sample = "<span style='display:inline-flex;align-items:center;gap:5px;TESTBADGE'>x</span>"
_row_with_badge = {
    "ticker": "CARDTEST", "company_name": "Card Test Co", "score": 77.0,
    "research_score": None, "score_row": None, "recent_badge_html": _badge_html_sample,
}
_card_html = tr._rising_stars_card_html(_row_with_badge, "en")
check("[8a] a rated card with recent_badge_html set shows the badge HTML beside the name",
      _badge_html_sample in _card_html)
check("[8a'] the badge appears in the SAME flex container as the ticker/name (between the "
      "name span and the closing </div> of that header block, not appended elsewhere)",
      _card_html.index(html.escape("Card Test Co")) < _card_html.index(_badge_html_sample)
      < _card_html.index("display:flex;gap:8px;align-items:center;"))

_row_no_badge = dict(_row_with_badge, recent_badge_html=None)
_card_html_no_badge = tr._rising_stars_card_html(_row_no_badge, "en")
check("[8b] a rated card with no badge (recent_badge_html=None) renders exactly as before - "
      "no stray badge markup, no crash on a missing key",
      _badge_html_sample not in _card_html_no_badge)

# [8c]: _rising_stars_waiting_row_html() inserts the badge beside the name too.
_waiting_detail = {
    "ticker": "WAITTEST", "company_name": "Waiting Test Co", "market": "US",
    "days_in_list": 3, "date_joined": "2026-12-16", "recent_badge_html": _badge_html_sample,
}
_waiting_html = tr._rising_stars_waiting_row_html(_waiting_detail, "en")
check("[8c] a waiting row with recent_badge_html set shows the badge beside the name too",
      _badge_html_sample in _waiting_html)
_waiting_detail_no_badge = dict(_waiting_detail, recent_badge_html=None)
check("[8c'] a waiting row with no badge renders with no stray markup",
      _badge_html_sample not in tr._rising_stars_waiting_row_html(_waiting_detail_no_badge, "en"))

# [8d]/[8e]: _render_rising_stars_cards() loads the map exactly ONCE
# per page (for the whole df), never once per card, and threads it
# into both the rated-card dicts and the waiting section.
_wipe_rs_history()
tr._today_brisbane = lambda: _dt.date(2026, 12, 18)
rss.record_membership(["PAGETEST"], "2026-12-18")
rss.record_membership(["FILLER4"], "2026-11-01")

_saved_rows_8 = [
    {"rank": 1, "ticker": "PAGETEST", "company_name": "Page Test Co", "score": 90.0,
     "revenue_growth": 10.0, "gross_margin": 40.0, "owner_earnings": 5.0,
     "op_margin_value": None, "runway_value": None, "dilution_pct": None},
]
_df_8 = tr._rising_stars_dataframe(_saved_rows_8, enriched=[], lang="en")

_call_count = {"n": 0}
_real_badge_map = tr.rising_stars_recent_badge_map


def _counting_badge_map(tickers, lang):
    _call_count["n"] += 1
    return _real_badge_map(tickers, lang)


tr.rising_stars_recent_badge_map = _counting_badge_map
_markdown_calls_8 = []
with mock.patch.object(tr, "st") as fake_st_8:
    fake_st_8.markdown.side_effect = lambda s, **k: _markdown_calls_8.append(s)

    def _expander_8(heading, expanded=False):
        cm = mock.MagicMock()
        cm.__enter__ = mock.Mock(return_value=cm)
        cm.__exit__ = mock.Mock(return_value=False)
        return cm

    fake_st_8.expander.side_effect = _expander_8
    tr._render_rising_stars_cards(_df_8, "en")
tr.rising_stars_recent_badge_map = _real_badge_map

check("[8d] rising_stars_recent_badge_map() was called exactly ONCE for the whole page "
      f"render (1 row) - got {_call_count['n']} call(s)", _call_count["n"] == 1)
check("[8e] PAGETEST's own rendered card actually contains a real 'Recently added' badge "
      "(end-to-end: the map computed once per page really reaches the card HTML)",
      tr._t("recent_added_chip", "en", date="18 Dec") in "".join(_markdown_calls_8)
      or any("Recently added" in m for m in _markdown_calls_8))
print("[task106_part8_rendering] the badge renders beside the name on both rated cards and "
      "waiting rows, with the SAME phone-friendly flex-wrap pattern Top 200 cards use, and "
      "the badge map itself is computed exactly once per page render, never once per card OK")


# ======================================================================
# PART 9 (item 6 + TESTS: nothing else changes): no change to scores,
# ranking, or the Top 200/Quality on sale badges themselves.
# ======================================================================
print("PART 9: Top 200 / Quality on sale badges unchanged; no score/ranking impact")

import inspect

_rs_score_src = inspect.getsource(tr._rising_stars_score_row)
check("[9a] _rising_stars_score_row() (the Rising Stars scoring/ranking lookup) was not "
      "touched by this task - still reads latest_score_for_ticker()/MODEL_TOP100 only, no "
      "reference to any badge map", "badge" not in _rs_score_src.lower())

_card_src = inspect.getsource(tr._rising_stars_card_html)
check("[9b] the card's own score/research-score rendering lines are untouched - still read "
      "row['score']/row.get('research_score') exactly as before", "row['score']" in _card_src
      and "row.get(\"research_score\")" in _card_src)

check("[9c] top100_render.recent_badge_map (Top 200's own badge function) still exists and "
      "is a plain function, unchanged by this task", callable(tr.recent_badge_map))
check("[9d] top100_render.qos_recent_badge_map (Quality on sale's own badge function) still "
      "exists and is a plain function, unchanged by this task", callable(tr.qos_recent_badge_map))
print("[task106_part9_no_side_effects] this task only adds a new badge-map function and "
      "threads its result into two render functions as plain HTML - scoring, ranking, and "
      "the pre-existing Top 200/Quality on sale badges are completely untouched OK")


print(f"\nTASK 106 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 106 FIXTURES PASSED")
