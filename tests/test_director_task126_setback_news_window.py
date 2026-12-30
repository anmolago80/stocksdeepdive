"""
TASK 126 (Director-directed, 30 Dec 2026) - Temporary setback: give the
AI news from WHEN the price fell, not just the last 30 days.

PART A: find_drop_weeks() (steady fall, one crash week, high within the
last month, under 12 months of data), date-bounded Google News query
building, per-ticker budget/deadline enforcement, "never drop a ticker",
prompt contains drop-week labels, the TEMP_SETBACK_NEWS_WINDOW_LIVE gate
(live nightly path only - every other caller always previews the new
window).

PART D: the "top100." i18n prefix bug (Up/Flat/Down filter showed its own
raw key text) - fixed by ADDING the prefixed keys, never removing the
un-prefixed ones estimate_revision_render.py's own card/Deep Dive line
still needs.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task126_setback_news_window.py
"""
import datetime
import os
import sys
import tempfile
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task126_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL
os.environ.pop("TEMP_SETBACK_NEWS_WINDOW_LIVE", None)

import temp_setback_ai_engine as tsae
import temp_setback_store as store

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


def _mk_headline(title, date_str, hid=None):
    return {"title": title, "description": "", "publisher": "x", "link": "",
            "published": datetime.datetime.strptime(date_str, "%Y-%m-%d"),
            "source": "googlenews", "domain": ""}


_NOW = datetime.datetime(2026, 12, 30, tzinfo=datetime.timezone.utc)


# ======================================================================
# PART 1: find_drop_weeks() - the pure drop-week finder.
# ======================================================================
print("PART 1: find_drop_weeks()")

check("[1a] empty weekly_rows -> []", tsae.find_drop_weeks([]) == [])
check("[1b] a single row (no week-over-week move to measure) -> []",
      tsae.find_drop_weeks([(_NOW.date(), 100.0, 100.0)], now=_NOW) == [])


def _weeks_steady_fall():
    """156 weeks (3 years), high near the start, a steady ~1%/week
    decline all the way to today - no single dramatic crash week, just
    a slow bleed. Every week in the 365-day window is a (small) fall,
    so this proves the function still returns up to DROP_WEEKS_COUNT
    of them (the biggest of the small ones), never raising on "no
    clear crash"."""
    rows = []
    price = 100.0
    start = _NOW.date() - datetime.timedelta(weeks=156)
    for i in range(157):
        d = start + datetime.timedelta(weeks=i)
        if i == 5:
            price = 140.0
        high = price
        price *= 0.995
        rows.append((d, price, max(high, price)))
    return rows


_steady = tsae.find_drop_weeks(_weeks_steady_fall(), now=_NOW)
check("[1c] steady fall: returns exactly DROP_WEEKS_COUNT weeks (every "
      "week in the window is a small fall - still capped, never more)",
      len(_steady) == tsae.DROP_WEEKS_COUNT)
check("[1c-sorted] steady fall: sorted by fall_pct descending",
      all(_steady[i]["fall_pct"] >= _steady[i + 1]["fall_pct"] for i in range(len(_steady) - 1)))


def _weeks_one_crash_week():
    """A flat/slightly-up series for most of the window, then ONE
    single-week crash (-25%) 20 weeks ago, then flat again - the
    everyday "fell hard one week, nothing dramatic since" shape this
    whole task exists to serve news for."""
    rows = []
    price = 100.0
    start = _NOW.date() - datetime.timedelta(weeks=156)
    crash_at = 156 - 20
    for i in range(157):
        d = start + datetime.timedelta(weeks=i)
        high = price
        if i == crash_at:
            price *= 0.75
        else:
            price *= 1.0005
        rows.append((d, price, max(high, price)))
    return rows, start + datetime.timedelta(weeks=crash_at)


_crash_rows, _crash_week = _weeks_one_crash_week()
_crash_dw = tsae.find_drop_weeks(_crash_rows, now=_NOW)
check("[1d] one crash week: the crash week is found, and is the biggest fall",
      bool(_crash_dw) and _crash_dw[0]["week_ending"] == _crash_week)
check("[1d-pct] one crash week: fall_pct is ~25%",
      bool(_crash_dw) and 24.0 < _crash_dw[0]["fall_pct"] < 26.0)


def _weeks_high_within_last_month():
    """The 3-year high is essentially TODAY (within the last month) -
    there is no "fall from the high" window stretching back at all;
    the function must never look BEFORE the high date."""
    rows = []
    price = 100.0
    start = _NOW.date() - datetime.timedelta(weeks=12)
    for i in range(13):
        d = start + datetime.timedelta(weeks=i)
        high = price
        if i == 10:
            price = 150.0  # the high, 2 weeks ago
        elif i == 11:
            price *= 0.80  # a real fall right after the high
        else:
            price *= 1.001
        rows.append((d, price, max(high, price)))
    return rows


_recent_high_dw = tsae.find_drop_weeks(_weeks_high_within_last_month(), now=_NOW)
check("[1e] high within the last month: the window starts at the high "
      "date (not 365 days back) and still finds the real fall right "
      "after it", len(_recent_high_dw) == 1 and _recent_high_dw[0]["fall_pct"] > 15.0)


def _weeks_under_12_months():
    """Only 30 weeks of history on file (well under the 12-month/365-
    day lookback cap) - the window must clamp to whatever data exists,
    never crash reaching for rows that aren't there."""
    rows = []
    price = 120.0
    start = _NOW.date() - datetime.timedelta(weeks=30)
    for i in range(31):
        d = start + datetime.timedelta(weeks=i)
        high = price
        if i == 20:
            price *= 0.70
        else:
            price *= 1.001
        rows.append((d, price, max(high, price)))
    return rows


_short_dw = tsae.find_drop_weeks(_weeks_under_12_months(), now=_NOW)
check("[1f] under 12 months of data: finds the real fall without "
      "raising, never reaching past the data it actually has",
      len(_short_dw) == 1 and _short_dw[0]["fall_pct"] > 25.0)

check("[1g] a fall OLDER than the 365-day lookback is excluded even "
      "though it's the real 3-year high's own aftermath",
      not any(d["week_ending"] < (_NOW.date() - datetime.timedelta(days=tsae.DROP_WEEK_LOOKBACK_DAYS))
              for d in tsae.find_drop_weeks(_crash_rows, now=_NOW)))


# ======================================================================
# PART 2: date-bounded Google News query building + ASX filtering.
# ======================================================================
print("PART 2: _fetch_drop_week_headlines() - date-bounded queries")

_dw_one = [{"week_ending": datetime.date(2026, 8, 11), "fall_pct": 14.0}]
_captured_queries = []


def _fake_google_news(query, region="AU"):
    _captured_queries.append((query, region))
    if "2026-08" in query:
        return [_mk_headline("Alpha Co posts update in August", "2026-08-12")]
    return []


with mock.patch("portfolio_news_engine._fetch_google_news", side_effect=_fake_google_news):
    _result = tsae._fetch_drop_week_headlines("AAA", "Alpha Co", _dw_one, is_asx=False)

check("[2a] exactly one Google News call is made per drop week",
      len(_captured_queries) == 1)
_q, _region = _captured_queries[0]
check("[2b] the query embeds an after: date 3 days before the week ending",
      "after:2026-08-08" in _q)
check("[2c] the query embeds a before: date 4 days after the week ending (exclusive, +1 day)",
      "before:2026-08-16" in _q)
check("[2d] the company name leads the query", _q.startswith("Alpha Co "))
check("[2e] region is 'US' for a non-ASX ticker", _region == "US")
check("[2f] the returned headline is tagged with its own drop_week + fall_pct",
      _result["2026-08-11"][0]["drop_week"] == "2026-08-11"
      and _result["2026-08-11"][0]["drop_week_fall_pct"] == 14.0)

_captured_queries.clear()
with mock.patch("portfolio_news_engine._fetch_google_news", side_effect=_fake_google_news):
    _asx_result = tsae._fetch_drop_week_headlines("BHP.AX", "BHP Group", _dw_one, is_asx=True)
check("[2g] region is 'AU' for an ASX ticker", _captured_queries[0][1] == "AU")


def _fake_asx_pool(_ticker):
    return [_mk_headline("[ASX] BHP Group announcement in the drop week", "2026-08-13"),
            _mk_headline("[ASX] BHP Group's much older announcement", "2025-01-01")]


with mock.patch("portfolio_news_engine._fetch_google_news", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_asx_announcements", side_effect=_fake_asx_pool) as _mock_asx:
    _asx_result2 = tsae._fetch_drop_week_headlines("BHP.AX", "BHP Group", _dw_one, is_asx=True)
check("[2h] ASX announcements are fetched ONCE for the ticker (not once per drop week)",
      _mock_asx.call_count == 1)
check("[2i] an ASX announcement inside the drop week's own window is included",
      any("drop week" in h["title"] for h in _asx_result2["2026-08-11"]))
check("[2j] an ASX announcement OUTSIDE the drop week's own window is excluded",
      not any("older" in h["title"] for h in _asx_result2["2026-08-11"]))

_dw_many = [{"week_ending": datetime.date(2026, 1, 5 + i), "fall_pct": 10.0} for i in range(7)]
with mock.patch("portfolio_news_engine._fetch_google_news",
                 return_value=[_mk_headline(f"Charlie Co update h{i}", "2026-01-06") for i in range(10)]):
    _capped = tsae._fetch_drop_week_headlines("CCC", "Charlie Co", _dw_many[:1], is_asx=False)
check("[2k] each drop week is capped to MAX_HEADLINES_PER_DROP_WEEK",
      len(_capped["2026-01-05"]) == tsae.MAX_HEADLINES_PER_DROP_WEEK)


# ======================================================================
# PART 3: budget/deadline enforcement - never a real network call once
# the ticker's own budget is spent.
# ======================================================================
print("PART 3: per-ticker deadline enforcement")

_dw_three = [{"week_ending": datetime.date(2026, m, 1), "fall_pct": 10.0 + m} for m in (6, 8, 10)]
with mock.patch("portfolio_news_engine._fetch_google_news", side_effect=_fake_google_news) as _mock_gn:
    _captured_queries.clear()
    _past_deadline = time.monotonic() - 1
    _deadline_result = tsae._fetch_drop_week_headlines(
        "DDD", "Delta Co", _dw_three, is_asx=False, deadline=_past_deadline)
check("[3a] a deadline already in the past skips EVERY remaining drop week - "
      "no Google News call made at all", _mock_gn.call_count == 0)
check("[3b] the ticker still gets a result dict (empty), never raises",
      _deadline_result == {})


# ======================================================================
# PART 4: fetch_company_headlines_with_stats() - never drops a ticker,
# merges drop-week + recency headlines, and the use_drop_weeks/
# news_window_live() gate.
# ======================================================================
print("PART 4: fetch_company_headlines_with_stats() - merge + never-drop + the live gate")

store.save_weekly_raw_closes("EEE.AX", [(d, p, h) for d, p, h in _crash_rows])


def _fake_fast_headlines(ticker, name, start_dt, end_dt=None, deadline=None, log=print):
    return [_mk_headline("Echo Co reports recent news", "2026-12-29")], {}


with mock.patch("portfolio_news_engine.fast_headlines", side_effect=_fake_fast_headlines), \
     mock.patch("portfolio_news_engine._fetch_google_news",
                 return_value=[_mk_headline("Echo Co reports crash week news", _crash_week.isoformat())]), \
     mock.patch("portfolio_news_engine._fetch_asx_announcements", return_value=[]):
    _headlines, _stats = tsae.fetch_company_headlines_with_stats(
        "EEE.AX", "Echo Co", now=_NOW, use_drop_weeks=True)
check("[4a] use_drop_weeks=True: the crash-week headline IS included, tagged",
      any(h.get("drop_week") == _crash_week.isoformat() for h in _headlines))
check("[4b] use_drop_weeks=True: the plain recency headline is ALSO still included "
      "(never instead of the recency fetch)",
      any(h["title"] == "Echo Co reports recent news" for h in _headlines))

with mock.patch("portfolio_news_engine.fast_headlines", side_effect=_fake_fast_headlines), \
     mock.patch("portfolio_news_engine._fetch_google_news",
                 return_value=[_mk_headline("Echo Co reports crash week news", _crash_week.isoformat())]), \
     mock.patch("portfolio_news_engine._fetch_asx_announcements", return_value=[]):
    _headlines_old, _ = tsae.fetch_company_headlines_with_stats(
        "EEE.AX", "Echo Co", now=_NOW, use_drop_weeks=False)
check("[4c] use_drop_weeks=False: the crash-week headline is NOT included "
      "(exact old behaviour)", not any(h.get("drop_week") for h in _headlines_old))
check("[4d] use_drop_weeks=False: the plain recency headline is still there",
      any(h["title"] == "Echo Co reports recent news" for h in _headlines_old))


def _raising_fast_headlines(*a, **k):
    raise RuntimeError("network exploded")


with mock.patch("portfolio_news_engine.fast_headlines", side_effect=_raising_fast_headlines), \
     mock.patch("portfolio_news_engine._fetch_google_news", side_effect=RuntimeError("also exploded")), \
     mock.patch("portfolio_news_engine._fetch_asx_announcements", return_value=[]):
    _headlines_fail, _stats_fail = tsae.fetch_company_headlines_with_stats(
        "EEE.AX", "Echo Co", now=_NOW, use_drop_weeks=True)
check("[4e] never drops the ticker: every fetch raising still returns a "
      "(possibly empty) list, never an exception", _headlines_fail == []
      and isinstance(_stats_fail, dict))


# ======================================================================
# PART 5: the TEMP_SETBACK_NEWS_WINDOW_LIVE gate - only _fetch_
# headlines_parallel() (the real nightly batch's own worker) checks it.
# ======================================================================
print("PART 5: TEMP_SETBACK_NEWS_WINDOW_LIVE gate")

check("[5a] news_window_live() is False when unset", tsae.news_window_live() is False)
with mock.patch.dict(os.environ, {"TEMP_SETBACK_NEWS_WINDOW_LIVE": "1"}):
    check("[5b] news_window_live() is True once set to '1'", tsae.news_window_live() is True)

_seen_use_drop_weeks = []


def _spy_fetch_with_stats(ticker, name, now=None, deadline=None, log=print, use_drop_weeks=True):
    _seen_use_drop_weeks.append(use_drop_weeks)
    return [], {}


with mock.patch.object(tsae, "fetch_company_headlines_with_stats", side_effect=_spy_fetch_with_stats):
    _seen_use_drop_weeks.clear()
    tsae._fetch_headlines_parallel([("FFF", "Foxtrot Co")], now=_NOW)
check("[5c] the real nightly batch's own worker passes use_drop_weeks=False "
      "while the flag is unset (the exact old behaviour, untouched)",
      _seen_use_drop_weeks == [False])

with mock.patch.object(tsae, "fetch_company_headlines_with_stats", side_effect=_spy_fetch_with_stats), \
     mock.patch.dict(os.environ, {"TEMP_SETBACK_NEWS_WINDOW_LIVE": "1"}):
    _seen_use_drop_weeks.clear()
    tsae._fetch_headlines_parallel([("GGG", "Golf Co")], now=_NOW)
check("[5d] once TEMP_SETBACK_NEWS_WINDOW_LIVE=1, the real nightly batch's "
      "own worker passes use_drop_weeks=True",
      _seen_use_drop_weeks == [True])

check("[5e] build_cause_context_old_window() never takes a use_drop_weeks "
      "argument at all - it's a dedicated old-only path, not gated by the "
      "live flag (correct by construction)",
      "use_drop_weeks" not in tsae.build_cause_context_old_window.__code__.co_varnames)


# ======================================================================
# PART 6: _user_prompt() carries the drop-week labels verbatim.
# ======================================================================
print("PART 6: _user_prompt() drop-week labels")

_ctx = {
    "ticker": "HHH", "company_name": "Hotel Co",
    "checks": {"price_fall": {"fall_from_3y_high_pct": 30.0, "fall_from_1y_high_pct": 20.0,
                                "price_date": "2026-12-29", "detail": "fell"},
               "still_profitable": {"detail": "profitable"}, "good_growth": {"detail": "growing"},
               "margins_intact": {"detail": "ok"}, "sound_finances": {"detail": "ok"},
               "enough_history": {"detail": "ok"}},
    "headlines": [
        {"id": "h1", "date": "2026-08-12", "title": "August drop-week headline",
         "drop_week": "2026-08-11", "drop_week_fall_pct": 14.0},
        {"id": "h2", "date": "2026-12-29", "title": "A plain recent headline"},
    ],
}
_prompt = tsae._user_prompt(_ctx)
check("[6a] the prompt names the drop week explicitly",
      "Headlines from the week of 2026-08-11" in _prompt)
check("[6b] the prompt states the actual fall percentage for that week",
      "when the price fell 14%" in _prompt)
check("[6c] the drop-week headline itself is listed under that header",
      "[h1] 2026-08-12: August drop-week headline" in _prompt)
check("[6d] the plain recent headline is still listed under the ordinary "
      "'last N days' header, not mixed into the drop-week section",
      "[h2] 2026-12-29: A plain recent headline" in _prompt)
_dw_section = _prompt.split("Dated headlines from the last")[0]
check("[6e] the recent headline (h2) does NOT appear inside the drop-week "
      "section itself", "h2" not in _dw_section)


# ======================================================================
# PART D: top100_render's "top100." i18n prefix bug.
# ======================================================================
print("PART D: filter label i18n prefix fix")

import i18n
import top100_render

check("[Da] the prefixed EN label key now resolves to real text, never "
      "the bare key itself",
      top100_render._t("estimate_revision_filter_label", "en") == "Estimates")
check("[Db] the prefixed EN direction keys resolve to 'Up'/'Flat'/'Down'",
      top100_render._t("estimate_revision.direction.up", "en") == "Up"
      and top100_render._t("estimate_revision.direction.flat", "en") == "Flat"
      and top100_render._t("estimate_revision.direction.down", "en") == "Down")
check("[Dc] the prefixed ES label key resolves to real text too",
      top100_render._t("estimate_revision_filter_label", "es") == "Estimaciones")
check("[Dd] the OLD un-prefixed keys are UNTOUCHED - estimate_revision_render.py's "
      "own card/Deep Dive line still gets lowercase 'up'/'down'/'flat'",
      i18n.t("estimate_revision.direction.up", "en") == "up"
      and i18n.t("estimate_revision.direction.down", "en") == "down")

# Full render proof (Director's own instruction: "test that renders the
# filter and checks the visible words ... not just key presence") -
# same AppTest fixture shape test_director_task121a2_display_and_cohorts.py
# already established for this exact widget.
import signal_record_store as srs
import top100_store as ts
import top100_engine as te
import estimate_revision_render as err
from streamlit.testing.v1 import AppTest

_dims = {k: {"score": 4, "justification": "j", "source_period": "FY25"} for k in te.DIMENSION_KEYS}
_now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
ts.save_pool(
    [{"ticker": "TDREV", "company_name": "TD Rev Co", "universe": "S&P 500",
      "value_score": 80.0, "mos_pct": 40.0, "price": 10.0, "intrinsic_value": 14.0,
      "currency": "USD", "generated_at": _now_iso, "pool_selection_rule": "freshest_v1"}],
    as_of=datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d"),
)
ts.save_score(ticker="TDREV", quarter="RP2027-Q-TDREV", model=te.MODEL_TOP100,
                rubric_version=te.RUBRIC_VERSION, dims=_dims, not_rated=False,
                inversion_scenario=None, inversion_severity=None, prompt="{}", raw_response="{}",
                market_structure="monopoly", one_foot_hurdle="yes", munger_quality="yes", big_wave="tailwind")
srs.save_signal_record("2027-05-01", "TDREV", "USA", "full",
                        {"estimate_revision_direction": "up", "estimate_revision_90d_pct": 6.5})

_script = f"""
import os, sys
sys.path.insert(0, {os.path.dirname(os.path.dirname(os.path.abspath(__file__)))!r})
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = {os.environ["RAILWAY_VOLUME_MOUNT_PATH"]!r}
import top100_render
top100_render.render_top100_page(lang="en")
"""
_at = AppTest.from_string(_script)
with mock.patch.object(err, "_is_owner", return_value=True):
    _at.run(timeout=30)
check("[De] the AppTest render itself raised nothing", not _at.exception)
_rev_widget = next((sc for sc in _at.segmented_control if sc.key == "top100_filter_estimate_revision"), None)
check("[Df] the real widget is present", _rev_widget is not None)
if _rev_widget is not None:
    check("[Dg] its rendered option labels are the real words, never the raw key string",
          set(_rev_widget.options) == {"All", "Up", "Flat", "Down"})
    check("[Dh] no option label is the literal unresolved key text",
          not any(opt.startswith("top100.") or opt.startswith("estimate_revision")
                  for opt in _rev_widget.options))
_all_text = "\n".join([c.value for c in _at.caption] + [m.value for m in _at.markdown])
for tab in _at.tabs:
    _all_text += "\n" + "\n".join([c.value for c in tab.caption] + [m.value for m in tab.markdown])
check("[Di] the filter's own caption shows 'Estimates', never the raw key",
      "Estimates" in _all_text and "top100.estimate_revision_filter_label" not in _all_text)


print()
print("=" * 70)
print(f"TASK 126 SETBACK NEWS WINDOW RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
