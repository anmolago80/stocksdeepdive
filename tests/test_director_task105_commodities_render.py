"""
TASK 105 (Director-directed, 18 Dec 2026) - commodities_render.py:
the switch truthy parsing, "Price not available"/proxy labelling on
the overview card, the driver/exposure/past-calls boxes, "what
changed this week", and the AI-off "no empty boxes" rule.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task105_commodities_render.py
"""
import datetime
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task105_render_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL
os.environ.pop("COMMODITIES_PUBLIC", None)
os.environ.pop("COMMODITIES_AI_LIVE", None)

import commodities_render as cr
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


# ======================================================================
# PART 1: switches - unset/false = owner-only, same convention as
# top100_render.TOP100_PUBLIC.
# ======================================================================
print("PART 1: switch truthy parsing")

check("[1a] COMMODITIES_PUBLIC unset -> False (owner-only by default)", cr._truthy(None) is False)
check("[1b] '1'/'true'/'yes'/'on' are all truthy",
      all(cr._truthy(v) for v in ("1", "true", "YES", "On")))
check("[1c] '0'/'false'/'' are not truthy", not any(cr._truthy(v) for v in ("0", "false", "")))


# ======================================================================
# PART 2: formatting helpers.
# ======================================================================
print("PART 2: formatting helpers")

check("[2a] a positive pct gets a '+' sign", cr._pct_str(0.051) == "+5.1%")
check("[2b] a negative pct gets the real minus sign (not an ASCII hyphen)",
      cr._pct_str(-0.051).startswith(cr._MINUS_SIGN))
check("[2c] None formats as 'n/a'", cr._pct_str(None) == "n/a")
check("[2d] a 4-digit price is comma-grouped with no decimals", cr._fmt_price(2740.0) == "2,740")
check("[2e] a sub-1000 price keeps 2 decimals", cr._fmt_price(5.1) == "5.10")


# ======================================================================
# PART 3: "what changed this week" - only recent label changes.
# ======================================================================
print("PART 3: recent_label_changes()")

_now = datetime.datetime(2026, 12, 18, tzinfo=datetime.timezone.utc)
store.save_label_state("gold", {
    "label": "tailwind", "pending_label": None, "pending_since": None,
    "history": [{"label": "tailwind", "date": "2026-12-15", "price": 2700.0}],
})
store.save_label_state("silver", {
    "label": "neutral", "pending_label": None, "pending_since": None,
    "history": [{"label": "neutral", "date": "2026-11-01", "price": 40.0}],
})
changes = cr.recent_label_changes("en", now=_now)
check("[3a] a label change within the last 7 days is included",
      any(c["name"] == "Gold" for c in changes))
check("[3b] a label change from over a month ago is excluded",
      not any(c["name"] == "Silver" for c in changes))

# TASK 105 Director fix (19 Dec 2026, item 1): the shared label-badge
# helper itself - empty string (no badge) for an unset label, a real
# pill otherwise.
check("[3c] _label_badge_html(None, ...) renders NOTHING - no badge at all",
      cr._label_badge_html(None, "en") == "")
check("[3d] _label_badge_html('tailwind', ...) renders the real 'Tailwind' pill",
      "Tailwind" in cr._label_badge_html("tailwind", "en"))


# ======================================================================
# PART 4: overview card - 'Price not available', proxy label, AI-text
# gating.
# ======================================================================
print("PART 4: _commodity_card_html()")

store.save_prices("wheat", None, False, [], [], None, None, error="No ticker configured")
card_html = cr._commodity_card_html("wheat", "en")
check("[4a] a commodity with no usable price shows 'Price not available' on its card",
      "Price not available" in card_html)
check("[4a-label] TASK 105 Director fix (19 Dec 2026, item 1): a commodity that has NEVER had a "
      "label confirmed (wheat's label_state was never saved above) shows NO label badge at all - "
      "never a 'Neutral' pill it was never actually given",
      "Neutral" not in card_html and "Tailwind" not in card_html and "Headwind" not in card_html)

# TASK 126 Director fix (30 Dec 2026): pin the "latest price" date
# relative to "now" rather than a hardcoded literal, so this fixture
# never ages past COMMODITIES_STALE_PRICE_DAYS no matter when the
# sweep actually runs.
_lithium_fresh_date = (datetime.datetime.now(datetime.timezone.utc)
                        - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
store.save_prices("lithium", "LIT", True,
                   [f"2026-{(i//4)+1:02d}-{(i%4)*7+1:02d}" for i in range(60)],
                   [100.0 + i for i in range(60)], _lithium_fresh_date, 159.0)
card_html_proxy = cr._commodity_card_html("lithium", "en")
check("[4b] a proxy-ticker commodity's card names the proxy",
      "Global X Lithium" in card_html_proxy)

store.save_commentary_attempt("lithium", True, good_fields={
    "summary": "s", "what_changed": "c", "card_tailwind": "Battery demand is strong.",
    "card_headwind": "Idle mines could restart.", "what_would_change": ["a", "b"],
})
with mock.patch.object(cr, "COMMODITIES_AI_LIVE", False), mock.patch.object(cr, "_is_owner", return_value=False):
    card_ai_off = cr._commodity_card_html("lithium", "en")
check("[4c] switch off, non-owner: the card shows NO tailwind/headwind text at all",
      "Battery demand is strong" not in card_ai_off)
with mock.patch.object(cr, "COMMODITIES_AI_LIVE", False), mock.patch.object(cr, "_is_owner", return_value=True):
    card_owner = cr._commodity_card_html("lithium", "en")
check("[4d] switch off, OWNER: the card DOES show the tailwind/headwind text",
      "Battery demand is strong" in card_owner)
with mock.patch.object(cr, "COMMODITIES_AI_LIVE", True), mock.patch.object(cr, "_is_owner", return_value=False):
    card_ai_on = cr._commodity_card_html("lithium", "en")
check("[4e] switch ON: the public now sees the text too",
      "Battery demand is strong" in card_ai_on)


# ======================================================================
# PART 5: driver box - populated vs empty, sourced link resolution.
# ======================================================================
print("PART 5: _driver_box_html()")

store.save_drivers("copper", [{
    "title": "Mine supply tight", "sentence": "Ageing mines.", "direction": "tailwind",
    "strength": "strong", "type": "recent", "first_seen": "2026-12-01",
    "last_supported": "2026-12-15", "source_ids": ["h1"], "refresh_support_count": 1,
}])
store.save_headlines("copper", [
    {"id": "h1", "title": "Copper mine supply disruption", "date": "2026-12-14",
     "link": "https://example.com/a", "source": "x"},
])
box_html = cr._driver_box_html("copper", "tailwind", "en")
check("[5a] a driver's own title/sentence appear in the tailwind box",
      "Mine supply tight" in box_html and "Ageing mines." in box_html)
check("[5b] the driver's resolved source renders as a real dated link",
      "https://example.com/a" in box_html and "2026-12-14" in box_html)

empty_box = cr._driver_box_html("copper", "headwind", "en")
check("[5c] a direction with no drivers renders a plain placeholder, not a crash",
      "<b style='font-size:15px'>" not in empty_box)


# ======================================================================
# PART 6: exposure box - populated vs genuinely-empty (never invented).
# ======================================================================
print("PART 6: _exposure_box_html()")

helps_html = cr._exposure_box_html("copper", "helps", "en")
check("[6a] copper's own helps list (SFR.AX/FCX/BHP.AX) renders",
      "SFR.AX" in helps_html and "FCX" in helps_html)

hurts_empty_html = cr._exposure_box_html("gold", "hurts", "en")
check("[6b] gold's empty hurts list shows the 'no exposure' note, never an invented company",
      "No company in this site" in hurts_empty_html)


# ======================================================================
# PART 7: past calls - history kept, empty state.
# ======================================================================
print("PART 7: _past_calls_html()")

past_calls_html = cr._past_calls_html("gold", "en")
check("[7a] gold's own saved label-change history renders as a dated chip",
      "2026-12-15" in past_calls_html)

past_calls_empty = cr._past_calls_html("wheat", "en")
check("[7b] a commodity with no history yet shows the empty-state note",
      "No label changes recorded yet" in past_calls_empty)


print(f"\nTASK 105 commodities_render RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 105 commodities_render FIXTURES PASSED")
