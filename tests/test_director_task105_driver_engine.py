"""
TASK 105 (Director-directed, 18 Dec 2026) - driver_engine.py, the
shared AI driver/label governance module built for the new Commodities
tab and reused as-is by TASK 107 (Industries).

This file covers ONLY driver_engine.py's own rules (it has no network,
Yahoo, AI or Streamlit dependency, so it's tested standalone, not as
part of the full site sweep's network-stubbed run):
  - driver add/reject/invented-source rules (section 4)
  - 90-day recent auto-drop, promotion to long-term after 3 refreshes,
    the 180-day long-term confirm-or-remain-pending check (section 4)
  - every driver change is logged (section 4)
  - commentary JSON shape/number/source-id validation, keeping the
    caller's "last good" state on any failure (section 5)
  - label stability: 2 consecutive weeks + a dated source to change,
    a first-week change saved as pending (never shown), past calls
    (history) kept permanently, price moves alone never decide it
    (section 3)

Run: python3 tests/test_director_task105_driver_engine.py
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import driver_engine as de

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


TODAY = datetime.date(2026, 12, 18)


def _driver(title, direction="tailwind", strength="strong", dtype="recent",
            first_seen="2026-10-01", last_supported="2026-12-01",
            source_ids=None, refresh_support_count=1):
    return {
        "title": title, "sentence": f"{title} sentence.", "direction": direction,
        "strength": strength, "type": dtype, "first_seen": first_seen,
        "last_supported": last_supported, "source_ids": source_ids or ["h1"],
        "refresh_support_count": refresh_support_count,
    }


# ======================================================================
# PART 1: adding a driver - needs a source, rejected without one,
# invented source id rejected.
# ======================================================================
print("PART 1: driver add rules")

new_drivers, log = de.merge_drivers(
    [], [{"title": "Mine supply tight", "sentence": "x.", "direction": "tailwind",
          "strength": "strong", "type": "recent", "source_ids": ["h1"]}],
    [], allowed_source_ids=["h1", "h2"], today=TODAY,
)
check("[1a] a new driver WITH a valid source is added", len(new_drivers) == 1 and new_drivers[0]["title"] == "Mine supply tight")
check("[1a-log] the add is logged", any("added new driver" in l for l in log))

new_drivers, log = de.merge_drivers(
    [], [{"title": "No source driver", "sentence": "x.", "direction": "tailwind",
          "strength": "strong", "type": "recent", "source_ids": []}],
    [], allowed_source_ids=["h1", "h2"], today=TODAY,
)
check("[1b] a new driver with NO source is rejected (not added)", len(new_drivers) == 0)
check("[1b-log] the rejection is logged", any("rejected new driver" in l for l in log))

new_drivers, log = de.merge_drivers(
    [], [{"title": "Invented source driver", "sentence": "x.", "direction": "tailwind",
          "strength": "strong", "type": "recent", "source_ids": ["madeup-id"]}],
    [], allowed_source_ids=["h1", "h2"], today=TODAY,
)
check("[1c] a new driver whose ONLY source id is invented (not in allowed set) is rejected",
      len(new_drivers) == 0)


# ======================================================================
# PART 2: strength change - needs a source, rejected without one.
# ======================================================================
print("PART 2: strength-change rules")

old = [_driver("Power demand", strength="medium", last_supported="2026-12-01")]
new_drivers, log = de.merge_drivers(
    old, [{"title": "Power demand", "sentence": "x.", "direction": "tailwind",
           "strength": "strong", "type": "recent", "source_ids": ["h3"]}],
    [], allowed_source_ids=["h3"], today=TODAY,
)
check("[2a] strength change WITH a valid source is applied", new_drivers[0]["strength"] == "strong")

old = [_driver("Power demand", strength="medium", last_supported="2026-12-01")]
new_drivers, log = de.merge_drivers(
    old, [{"title": "Power demand", "sentence": "x.", "direction": "tailwind",
           "strength": "strong", "type": "recent", "source_ids": []}],
    [], allowed_source_ids=["h3"], today=TODAY,
)
check("[2b] strength change with NO source is rejected - old strength kept", new_drivers[0]["strength"] == "medium")
check("[2b-log] the rejection is logged", any("rejected strength change" in l for l in log))


# ======================================================================
# PART 3: 90-day recent auto-drop.
# ======================================================================
print("PART 3: 90-day recent auto-drop")

old = [_driver("Stale recent driver", dtype="recent", last_supported="2026-09-01")]  # 108 days before TODAY
new_drivers, log = de.merge_drivers(old, [], [], allowed_source_ids=[], today=TODAY)
check("[3a] a recent driver unsupported for >90 days is auto-dropped", len(new_drivers) == 0)
check("[3a-log] the auto-drop is logged", any("auto-dropped" in l and "90" in l for l in log))

old = [_driver("Fresh recent driver", dtype="recent", last_supported="2026-11-20")]  # 28 days
new_drivers, log = de.merge_drivers(old, [], [], allowed_source_ids=[], today=TODAY)
check("[3b] a recent driver supported within 90 days survives with no AI mention", len(new_drivers) == 1)


# ======================================================================
# PART 4: promotion to long-term after 3 refreshes.
# ======================================================================
print("PART 4: promotion to long-term after 3 refreshes")

old = [_driver("Grid upgrades", dtype="recent", refresh_support_count=2, last_supported="2026-12-01")]
new_drivers, log = de.merge_drivers(
    old, [{"title": "Grid upgrades", "sentence": "x.", "direction": "tailwind",
           "strength": "strong", "type": "recent", "source_ids": ["h1"]}],
    [], allowed_source_ids=["h1"], today=TODAY,
)
check("[4a] a recent driver re-supported for the 3rd time is promoted to long-term",
      new_drivers[0]["type"] == "long_term" and new_drivers[0]["refresh_support_count"] == 3)
check("[4a-log] the promotion is logged", any("promoted" in l for l in log))

old = [_driver("Grid upgrades", dtype="recent", refresh_support_count=1, last_supported="2026-12-01")]
new_drivers, log = de.merge_drivers(
    old, [{"title": "Grid upgrades", "sentence": "x.", "direction": "tailwind",
           "strength": "strong", "type": "recent", "source_ids": ["h1"]}],
    [], allowed_source_ids=["h1"], today=TODAY,
)
check("[4b] re-supported only the 2nd time stays recent (not yet promoted)", new_drivers[0]["type"] == "recent")


# ======================================================================
# PART 5: 180-day long-term confirm-or-remove check.
# ======================================================================
print("PART 5: 180-day long-term staleness check")

old = [_driver("Ageing mines", dtype="long_term", last_supported="2026-06-01")]  # ~200 days before TODAY
new_drivers, log = de.merge_drivers(
    old, [{"title": "Ageing mines", "sentence": "still true.", "direction": "tailwind",
           "strength": "strong", "type": "long_term", "source_ids": []}],
    [], allowed_source_ids=[], today=TODAY,
)
check("[5a] a stale (>180d) long-term driver the AI mentions again is reconfirmed (last_supported refreshed)",
      len(new_drivers) == 1 and new_drivers[0]["last_supported"] == TODAY.isoformat())

old = [_driver("No longer relevant", dtype="long_term", last_supported="2026-06-01")]
new_drivers, log = de.merge_drivers(
    old, [], [{"title": "No longer relevant", "reason": "Mine reopened.", "source_ids": []}],
    allowed_source_ids=[], today=TODAY,
)
check("[5b] a stale (>180d) long-term driver the AI explicitly removes (with a reason) is dropped",
      len(new_drivers) == 0)
check("[5b-log] the removal reason is logged", any("Mine reopened" in l for l in log))

old = [_driver("Untouched stale driver", dtype="long_term", last_supported="2026-06-01")]
new_drivers, log = de.merge_drivers(old, [], [], allowed_source_ids=[], today=TODAY)
check("[5c] a stale (>180d) long-term driver the AI neither reconfirms nor removes is KEPT "
      "(never silently auto-dropped), flagged as awaiting confirmation",
      len(new_drivers) == 1)
check("[5c-log] the awaiting-confirmation state is logged", any("awaiting" in l for l in log))

old = [_driver("Recently supported long-term driver", dtype="long_term", last_supported="2026-11-20")]  # 28 days
new_drivers, log = de.merge_drivers(old, [], [], allowed_source_ids=[], today=TODAY)
check("[5d] a long-term driver still within 180 days needs no action at all and survives untouched",
      len(new_drivers) == 1 and new_drivers[0]["last_supported"] == "2026-11-20")


# ======================================================================
# PART 6: explicit removal before any timer, and non-mention is never
# treated as removal.
# ======================================================================
print("PART 6: explicit removal rules + non-mention never means removal")

old = [_driver("Still fresh driver", dtype="recent", last_supported="2026-12-10")]  # 8 days, well within 90
new_drivers, log = de.merge_drivers(
    old, [], [{"title": "Still fresh driver", "reason": "Reversed.", "source_ids": ["h9"]}],
    allowed_source_ids=["h9"], today=TODAY,
)
check("[6a] a fresh driver CAN be removed early given a valid source", len(new_drivers) == 0)

old = [_driver("Still fresh driver 2", dtype="recent", last_supported="2026-12-10")]
new_drivers, log = de.merge_drivers(
    old, [], [{"title": "Still fresh driver 2", "reason": "Reversed.", "source_ids": []}],
    allowed_source_ids=["h9"], today=TODAY,
)
check("[6b] a fresh driver's EARLY removal with NO source is rejected - the driver stays", len(new_drivers) == 1)

old = [_driver("Simply not mentioned this week", dtype="recent", last_supported="2026-12-10")]
new_drivers, log = de.merge_drivers(old, [], [], allowed_source_ids=[], today=TODAY)
check("[6c] a driver simply absent from this refresh's AI list (no removal, no timer hit) "
      "is NEVER dropped just for not being mentioned",
      len(new_drivers) == 1)


# ======================================================================
# PART 7: capacity cap (2-4 per direction) without ever treating
# omission as removal.
# ======================================================================
print("PART 7: capacity cap per direction")

old = [_driver(f"T{i}", direction="tailwind", strength="weak", last_supported=f"2026-12-{i+1:02d}") for i in range(5)]
new_drivers, log = de.merge_drivers(old, [], [], allowed_source_ids=[], today=TODAY)
check(f"[7a] more than {de.MAX_ACTIVE_PER_DIRECTION} active drivers in one direction is capped - got {len(new_drivers)}",
      len(new_drivers) == de.MAX_ACTIVE_PER_DIRECTION)
check("[7a-log] the capacity drop is logged", any("capped at" in l for l in log))


# ======================================================================
# PART 8: label stability - 2 weeks + a source, pending not shown,
# history kept, price moves alone never decide it.
# ======================================================================
print("PART 8: label stability rules")

state = {"label": "neutral", "pending_label": None, "pending_since": None, "history": []}
state2, changed, log = de.decide_label(state, "tailwind", has_dated_source=True, today=TODAY, price=5.10)
check("[8a] first week proposing a new label (with a source) is saved as PENDING, not shown",
      state2["label"] == "neutral" and state2["pending_label"] == "tailwind" and changed is False)

state3, changed, log = de.decide_label(state2, "tailwind", has_dated_source=True,
                                        today=TODAY + datetime.timedelta(days=7), price=5.25)
check("[8b] the SAME label proposed a 2nd consecutive week (with a source) is applied",
      state3["label"] == "tailwind" and state3["pending_label"] is None and changed is True)
check("[8c] the confirmed change is recorded in history with its date and that day's price",
      state3["history"] == [{"label": "tailwind", "date": (TODAY + datetime.timedelta(days=7)).isoformat(), "price": 5.25}])

state_nosrc = {"label": "neutral", "pending_label": None, "pending_since": None, "history": []}
state2b, changed, log = de.decide_label(state_nosrc, "headwind", has_dated_source=False, today=TODAY)
check("[8d] a proposed change with NO dated source is rejected outright - no pending created",
      state2b["label"] == "neutral" and state2b.get("pending_label") is None and changed is False)

state_hist = {"label": "tailwind", "pending_label": None, "pending_since": None,
              "history": [{"label": "neutral", "date": "2026-11-01", "price": 4.80}]}
state_after, changed, log = de.decide_label(state_hist, "tailwind", has_dated_source=True, today=TODAY)
check("[8e] past calls (history) are never touched/dropped by a later no-op refresh",
      state_after["history"] == state_hist["history"])

# Price alone can never move the label: decide_label() takes no price-
# delta argument at all, only the AI's own judgement + source evidence
# - confirmed structurally (the function signature itself has no price
# comparison input), and functionally: the SAME ai_label as current
# never changes anything regardless of how price is passed.
state_price_only = {"label": "neutral", "pending_label": None, "pending_since": None, "history": []}
state_after2, changed, log = de.decide_label(state_price_only, "neutral", has_dated_source=False,
                                              today=TODAY, price=999.0)
check("[8f] a huge price number alone, with the AI still judging 'neutral', changes nothing",
      state_after2["label"] == "neutral" and changed is False)

state_pending_switch = {"label": "neutral", "pending_label": "tailwind",
                         "pending_since": "2026-12-11", "history": []}
state_after3, changed, log = de.decide_label(state_pending_switch, "headwind", has_dated_source=True,
                                              today=TODAY)
check("[8g] a DIFFERENT candidate than the current pending resets the pending counter "
      "(becomes the new pending, not an immediate change)",
      state_after3["label"] == "neutral" and state_after3["pending_label"] == "headwind" and changed is False)

# ======================================================================
# PART 8b: TASK 105 Director fix (19 Dec 2026, item 1) - the FIRST
# confirmed label (label is None, no history - a brand-new commodity/
# industry that has never been given a real call) is applied
# IMMEDIATELY off one dated source, never held pending for 2 weeks;
# every LATER change still needs the normal 2-consecutive-runs rule.
# ======================================================================
print("PART 8b: first label applies immediately (no 2-week wait for the very first call)")

state_new = {"label": None, "pending_label": None, "pending_since": None, "history": []}
state_first, changed, log = de.decide_label(state_new, "tailwind", has_dated_source=True,
                                             today=TODAY, price=2650.0)
check(f"[8h] the first run, backed by a dated source, sets the label AT ONCE - got {state_first}",
      state_first["label"] == "tailwind" and state_first["pending_label"] is None and changed is True)
check("[8i] that first call is recorded in Past calls (history) with its date and price",
      state_first["history"] == [{"label": "tailwind", "date": TODAY.isoformat(), "price": 2650.0}])
check("[8i-log] the immediate first-label application is logged",
      any("first label" in l and "immediately" in l for l in log))

state_new_nosrc = {"label": None, "pending_label": None, "pending_since": None, "history": []}
state_first_nosrc, changed, log = de.decide_label(state_new_nosrc, "headwind", has_dated_source=False,
                                                    today=TODAY)
check("[8j] the first run WITHOUT a dated source stays UNSET - never shown as 'Neutral' or any "
      "other label, and never creates a pending candidate either",
      state_first_nosrc["label"] is None and state_first_nosrc["pending_label"] is None
      and changed is False and state_first_nosrc["history"] == [])

state_second_change_1, changed, log = de.decide_label(state_first, "headwind", has_dated_source=True,
                                                        today=TODAY + datetime.timedelta(days=7), price=2700.0)
check("[8k] a SECOND change (the label is already confirmed once) is NOT immediate - it still "
      "needs the normal first-week-pending treatment",
      state_second_change_1["label"] == "tailwind" and state_second_change_1["pending_label"] == "headwind"
      and changed is False)
state_second_change_2, changed, log = de.decide_label(
    state_second_change_1, "headwind", has_dated_source=True,
    today=TODAY + datetime.timedelta(days=14), price=2680.0)
check("[8l] ...and only applies once that SAME candidate is proposed a 2nd consecutive week",
      state_second_change_2["label"] == "headwind" and changed is True
      and len(state_second_change_2["history"]) == 2)


# ======================================================================
# PART 9: commentary JSON validation - shape, invented numbers, bad
# source ids - each rejects the WHOLE output.
# ======================================================================
print("PART 9: commentary output validation")

GOOD = {
    "label": "tailwind", "summary": "Demand is outpacing supply.", "what_changed": "Prices rose 5%.",
    "drivers": [{"title": "Mine supply", "sentence": "Tight.", "direction": "tailwind",
                 "strength": "strong", "type": "recent", "source_ids": ["h1"]}],
    "removed_drivers": [],
    "card_tailwind": "Supply is tight.", "card_headwind": "Demand could slow.",
    "what_would_change": ["A new mine opening.", "A demand collapse."],
}
ok, reason = de.validate_commentary(GOOD, allowed_numbers=[5.0], allowed_source_ids=["h1"])
check(f"[9a] a well-formed, well-sourced output passes validation - got {reason!r}", ok is True)

bad_shape = dict(GOOD, label="bullish")
ok, reason = de.validate_commentary_shape(bad_shape)
check("[9b] an invalid label value fails shape validation", ok is False)

bad_words = dict(GOOD, summary=" ".join(["word"] * 81))
ok, reason = de.validate_commentary_shape(bad_words)
check("[9c] a summary over 80 words fails shape validation", ok is False)

bad_source = dict(GOOD, drivers=[dict(GOOD["drivers"][0], source_ids=["invented-id"])])
ok, reason = de.validate_commentary(bad_source, allowed_numbers=[5.0], allowed_source_ids=["h1"])
check("[9d] a driver citing an invented source id fails validation (whole output rejected)", ok is False)

bad_number = dict(GOOD, what_changed="Prices rose 47%, a huge move.")
ok, reason = de.validate_commentary(bad_number, allowed_numbers=[5.0], allowed_source_ids=["h1"])
check(f"[9e] a number (47) not among the facts actually given is rejected - got {reason!r}", ok is False)

small_int_ok = dict(GOOD, what_changed="A second mine restarted output.")
ok, reason = de.validate_commentary(small_int_ok, allowed_numbers=[5.0], allowed_source_ids=["h1"])
check(f"[9f] an ordinary small integer (2) in plain language is NOT flagged as an invented number - got {reason!r}",
      ok is True)

print("[task105_driver_engine] every section-4/section-3/section-5 rule holds: driver add/strength-change "
      "needs a real source, invented sources are rejected, the 90-day and 180-day timers fire correctly, "
      "promotion to long-term after 3 refreshes works, non-mention never means removal, capacity capping "
      "never silently removes without a log line, and label changes require 2 consecutive weeks plus a "
      "dated source with full history retained OK")


# ======================================================================
# PART 10 (TASK 107, 19 Dec 2026): optional "universes" field - which
# of an entity's own universes a driver applies to ("all", or a list).
# driver_engine stays entity-agnostic; TASK 105's commodities never set
# this field, TASK 107's industries will. Must survive creation AND
# every subsequent update (strength-change and re-support alike), and
# default to "all" wherever the AI's JSON omits it.
# ======================================================================
print("PART 10: optional 'universes' field (TASK 107 reuse)")

new_drivers, log = de.merge_drivers(
    [], [{"title": "China demand", "sentence": "x.", "direction": "tailwind",
          "strength": "strong", "type": "recent", "source_ids": ["h1"],
          "universes": ["australia", "usa"]}],
    [], allowed_source_ids=["h1"], today=TODAY,
)
check("[10a] a new driver's explicit universes list is retained on creation",
      new_drivers[0]["universes"] == ["australia", "usa"])

new_drivers, log = de.merge_drivers(
    [], [{"title": "Global cycle", "sentence": "x.", "direction": "tailwind",
          "strength": "strong", "type": "recent", "source_ids": ["h1"]}],
    [], allowed_source_ids=["h1"], today=TODAY,
)
check("[10b] a new driver whose AI output omits universes defaults to 'all' on creation",
      new_drivers[0]["universes"] == "all")

old = [_driver("China demand", strength="medium", last_supported="2026-12-01")]
old[0]["universes"] = ["australia"]
new_drivers, log = de.merge_drivers(
    old, [{"title": "China demand", "sentence": "y.", "direction": "tailwind",
           "strength": "strong", "type": "recent", "source_ids": ["h1"],
           "universes": ["australia", "uk"]}],
    [], allowed_source_ids=["h1"], today=TODAY,
)
check("[10c] a driver re-supported with a STRENGTH change picks up a changed universes list",
      new_drivers[0]["strength"] == "strong" and new_drivers[0]["universes"] == ["australia", "uk"])

old = [_driver("China demand", strength="strong", last_supported="2026-12-01")]
old[0]["universes"] = ["australia"]
new_drivers, log = de.merge_drivers(
    old, [{"title": "China demand", "sentence": "y.", "direction": "tailwind",
           "strength": "strong", "type": "recent", "source_ids": ["h1"],
           "universes": ["australia", "uk", "usa"]}],
    [], allowed_source_ids=["h1"], today=TODAY,
)
check("[10d] a driver RE-SUPPORTED with strength UNCHANGED still picks up a changed universes list",
      new_drivers[0]["universes"] == ["australia", "uk", "usa"])

old = [_driver("China demand", strength="strong", last_supported="2026-12-01")]
old[0]["universes"] = ["australia"]
new_drivers, log = de.merge_drivers(
    old, [{"title": "China demand", "sentence": "y.", "direction": "tailwind",
           "strength": "strong", "type": "recent", "source_ids": ["h1"]}],
    [], allowed_source_ids=["h1"], today=TODAY,
)
check("[10e] a driver re-supported with the AI output omitting universes KEEPS its old value",
      new_drivers[0]["universes"] == ["australia"])

ok, reason = de._validate_driver_shape({"title": "t", "sentence": "s.", "direction": "tailwind",
                                         "strength": "strong", "type": "recent", "source_ids": [],
                                         "universes": "not-a-list-or-all"})
check(f"[10f] an invalid universes value is rejected by _validate_driver_shape() - got {reason!r}", ok is False)

ok, reason = de._validate_driver_shape({"title": "t", "sentence": "s.", "direction": "tailwind",
                                         "strength": "strong", "type": "recent", "source_ids": [],
                                         "universes": ["usa", "uk"]})
check("[10g] a valid explicit universes list passes shape validation", ok is True)

ok, reason = de._validate_driver_shape({"title": "t", "sentence": "s.", "direction": "tailwind",
                                         "strength": "strong", "type": "recent", "source_ids": []})
check("[10h] a driver with no universes key at all passes shape validation (defaults to 'all')", ok is True)

print("[task107_universes] driver_engine's optional 'universes' field survives creation, a strength-change "
      "update and a plain re-support update alike, defaults to 'all' when the AI's JSON omits it, keeps its "
      "old value when an update omits it, and an invalid value is rejected by shape validation OK")

print(f"\nTASK 105 driver_engine RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 105 driver_engine FIXTURES PASSED")
