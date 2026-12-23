"""
TASK 107 (Director-directed, 19 Dec 2026) - industries_render.py: the
switch truthy parsing, label badge/text helpers, duration formatting,
"what changed" (recent_label_changes), summary counts, and the
universe-aware strongest-driver selection. Mirrors TASK 105's own
test_director_task105_commodities_render.py in scope: pure/logic-
level helpers only, never the full Streamlit render_*_view()
functions (which need a real app/session context).

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task107_industries_render.py
"""
import datetime
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task107_render_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL
os.environ.pop("INDUSTRIES_PUBLIC", None)
os.environ.pop("INDUSTRIES_AI_LIVE", None)

import industries_render as ir
import industries_store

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
# PART 1: switches.
# ======================================================================
print("PART 1: switch truthy parsing")

check("[1a] INDUSTRIES_PUBLIC unset -> False (owner-only by default)", ir._truthy(None) is False)
check("[1b] '1'/'true'/'yes'/'on' are all truthy", all(ir._truthy(v) for v in ("1", "true", "YES", "On")))
check("[1c] '0'/'false'/'' are not truthy", not any(ir._truthy(v) for v in ("0", "false", "")))


# ======================================================================
# PART 2: label badge/text helpers.
# ======================================================================
print("PART 2: label badge/text helpers")

check("[2a] None label -> no badge at all (empty string)", ir._label_badge_html(None, "en") == "")
check("[2b] 'Long bull' badge uses the bull (green) color", "6fe0a0" in ir._label_badge_html("Long bull", "en"))
check("[2c] 'Short bear' badge uses the bear (red) color", "fb9aa8" in ir._label_badge_html("Short bear", "en"))
check("[2d] 'Neutral' badge uses the neutral (amber) color", "fbbf24" in ir._label_badge_html("Neutral", "en"))
check("[2e] _label_key() lowercases and replaces spaces", ir._label_key("Long bull") == "long_bull")
check("[2f] _label_key(None) defaults to 'neutral'", ir._label_key(None) == "neutral")
check("[2g] _no_label_text() distinguishes too_few_companies vs not_enough_history",
      ir._no_label_text("too_few_companies", "en") != ir._no_label_text("not_enough_history", "en"))


# ======================================================================
# PART 3: duration formatting - calendar date vs 'at least N months'.
# ======================================================================
print("PART 3: _duration_text()")

d0 = datetime.date(2026, 6, 1)
result_date = {"start_date": d0, "approx": False, "weeks": 30}
check("[3a] a normal (non-approx) phase shows a calendar date",
      "2026-06-01" in ir._duration_text(result_date, "en"))

result_approx = {"start_date": d0, "approx": True, "weeks": 52}
text_approx = ir._duration_text(result_approx, "en")
check("[3b] an approx (since_data_start) phase shows 'at least N months', never a calendar date",
      "2026-06-01" not in text_approx and "least" in text_approx.lower())
check("[3c] no result at all -> empty string", ir._duration_text(None, "en") == "")
check("[3d] no start_date -> empty string", ir._duration_text({"start_date": None}, "en") == "")


# ======================================================================
# PART 4: _pct_str().
# ======================================================================
print("PART 4: _pct_str()")

check("[4a] a positive pct gets a '+' sign", ir._pct_str(5.1) == "+5.1%")
check("[4b] a negative pct gets the real minus sign", ir._pct_str(-5.1).startswith("\u2212"))
check("[4c] None formats as 'n/a'", ir._pct_str(None) == "n/a")


# ======================================================================
# PART 5: recent_label_changes() - reads industries_label_log.
# ======================================================================
print("PART 5: recent_label_changes()")

now = datetime.datetime(2026, 12, 19, tzinfo=datetime.timezone.utc)
industries_store.save_industry_result(
    "banks", "australia",
    {"label": "Short bull", "reason": None, "start_date": datetime.date(2026, 12, 13),
     "approx": False, "weeks": 1, "pct_change_since_began": 2.0, "n_companies": 6,
     "events": [{"type": "start", "date": datetime.date(2026, 12, 13), "direction": "up"}]},
    pct_uptrend=60.0, now=now.isoformat(),
)
changes = ir.recent_label_changes("en", now=now)
check("[5a] a recent phase-start event shows up in recent_label_changes()",
      any(c["industry_name"] == "Banks" and c["universe"] == "australia" for c in changes))

old_now = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
old_changes = ir.recent_label_changes("en", now=now + datetime.timedelta(days=60))
check("[5b] an event older than the 14-day window no longer shows up",
      not any(c["industry_name"] == "Banks" for c in old_changes))


# ======================================================================
# PART 6: _summary_counts() - bucket counts by phase.
# ======================================================================
print("PART 6: _summary_counts()")

counts = ir._summary_counts("australia")
check("[6a] the Australia/Banks 'Short bull' result is counted under short_bull", counts["short_bull"] >= 1)
check("[6b] every industry with no saved result counts as no_label",
      counts["no_label"] == len(__import__("industries_config").INDUSTRIES_BY_KEY) - 1)


# ======================================================================
# PART 7: _strongest_driver_for() - universe-aware fallback.
# ======================================================================
print("PART 7: _strongest_driver_for()")

drivers = [
    {"title": "Global demand", "sentence": "x", "direction": "tailwind", "strength": "strong",
     "universes": ["usa"]},
    {"title": "AU lending", "sentence": "y", "direction": "tailwind", "strength": "medium",
     "universes": ["australia"]},
    {"title": "Everywhere", "sentence": "z", "direction": "tailwind", "strength": "weak", "universes": "all"},
]
check("[7a] the strongest driver that APPLIES to the selected universe wins, even if a stronger one doesn't apply",
      ir._strongest_driver_for(drivers, "australia", "tailwind")["title"] == "AU lending")
check("[7b] a universe with no specific driver falls back to the 'all' driver",
      ir._strongest_driver_for(drivers, "canada", "tailwind")["title"] == "Everywhere")
check("[7c] the strongest-applying driver for 'usa' is the usa-specific one (strongest overall)",
      ir._strongest_driver_for(drivers, "usa", "tailwind")["title"] == "Global demand")
check("[7d] no driver of that direction at all -> None",
      ir._strongest_driver_for(drivers, "usa", "headwind") is None)


print(f"\nTASK 107 industries_render RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 107 industries_render FIXTURES PASSED")
