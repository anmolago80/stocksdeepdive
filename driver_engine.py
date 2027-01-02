"""
driver_engine.py - shared AI driver/label governance rules.

TASK 105 (Commodities, 18 Dec 2026) built this as ONE shared module so
TASK 107 (Industries) can reuse it as-is: both features show a set of
"drivers" (tailwind/headwind factors behind an entity's price/outlook)
plus a stability-gated Tailwind/Neutral/Headwind label, re-judged
periodically by one AI call that reads the current drivers, recent
price action and a batch of dated headlines.

This module holds ONLY the governance rules - no network call, no AI
call, no Yahoo/yfinance dependency, no *_store.py of its own - so it
is fully unit-testable and entity-agnostic (a commodity, an industry,
anything sharing this driver/label shape). The caller (commodities_
engine.py, and later an industries_engine.py) owns: fetching
headlines, calling the AI, persisting the returned state in its own
store, and deciding what's shown on the page.

Why the rules are enforced HERE, in code, not left to the prompt: an
AI model asked to "track drivers over time" will drift - inventing a
driver because the previous one's wording sounded weak, forgetting a
real one because this week's top-4 ranking left it out, or citing a
headline that was never actually given to it. Every rule below is a
deterministic, testable gate the AI's raw JSON output must pass
before it can change anything; a rejected change leaves the prior,
already-validated state untouched (never a guess, never a silent
drift).

Shapes
------
driver = {
    "title": str,                 # stable identity key, matched case-
                                   # insensitively across refreshes
    "sentence": str,               # one sentence, cause and effect
    "direction": "tailwind" | "headwind",
    "strength": "strong" | "medium" | "weak",
    "type": "recent" | "long_term",
    "first_seen": "YYYY-MM-DD",
    "last_supported": "YYYY-MM-DD",
    "source_ids": [str, ...],      # headline ids that last supported it
    "refresh_support_count": int,  # consecutive refreshes a RECENT
                                    # driver has been re-supported in -
                                    # hitting PROMOTE_AFTER_REFRESHES
                                    # promotes it to "long_term"
}

label_state = {
    "label": "tailwind" | "neutral" | "headwind",   # the EFFECTIVE,
                                                       # shown label
    "pending_label": str or None,
    "pending_since": "YYYY-MM-DD" or None,
    "history": [{"label": ..., "date": "YYYY-MM-DD", "price": float}, ...],
}

ai_drivers_output (the AI's current top-ranked pick, NOT an exhaustive
re-statement of every driver ever created - see merge_drivers()'s own
docstring for why non-mention is never treated as removal) = [
    {"title": str, "sentence": str, "direction": ..., "strength": ...,
     "type": "recent" | "long_term", "source_ids": [str, ...]}, ...
]
removed_drivers_output (the AI's explicit request to drop a driver -
the ONLY way, besides the two automatic timers below, that a driver
is ever removed) = [
    {"title": str, "reason": str, "source_ids": [str, ...]}, ...
]
"""
import re

RECENT_AUTO_DROP_DAYS = 90
LONG_TERM_CONFIRM_DAYS = 180
PROMOTE_AFTER_REFRESHES = 3
MAX_ACTIVE_PER_DIRECTION = 4
LABELS = ("tailwind", "neutral", "headwind")
DIRECTIONS = ("tailwind", "headwind")
STRENGTHS = ("strong", "medium", "weak")
DRIVER_TYPES = ("recent", "long_term")

# TASK 142 PART B (Director-directed, owner-approved, 2 Jan 2027) -
# the context in which a "-" is read as a minus sign, never ordinary
# word-hyphenation: at the very start of the text, or right after
# whitespace, "(", "[", "/", ":", "=", "~" or "\u2248" ("≈") - never
# right after a letter or digit. Root cause this fixes (live logs, 2
# Jan 02:15 UTC): REX's own "the 3-of-5 FCF-positive record" was read
# as containing the invented number "-5" - that hyphen sits between
# the letter "f" and the digit "5" (ordinary hyphenation), not a
# sign. Shared by _NUMBER_RE and SCALED_NUMBER_RE below so prompt-
# side extraction (allowed_numbers_from_prompt()/allowed_numbers_and_
# scaled()) and output-side checking (validate_no_invented_numbers()/
# find_invented_number_in_texts()) stay consistent either way - never
# a second copy of this rule.
_MINUS_SIGN_CONTEXT = r"(?:(?<![^\s(\[/:=~\u2248])-)?"
_NUMBER_RE = re.compile(rf"(?<!\d){_MINUS_SIGN_CONTEXT}\d+(?:\.\d+)?")
_PROMPT_YEAR_RANGE = range(1990, 2101)
_THOUSANDS_COMMA_RE = re.compile(r"(?<=\d),(?=\d{3}(?:[^\d]|$))")

# TASK 131 PART A (Director-directed, owner-approved, 30 Dec 2026) -
# shared home for every AI validator's own "a number immediately
# followed by a TIME UNIT is a duration, not an invented figure" rule
# (temp_setback_v2_ai_engine.py's recovery_signals.expected_timing,
# cyclical_gems_ai_engine.py's watch_signals, each of which the AI is
# explicitly asked to phrase with a rough timing - "Next 12-18
# months", "an 18-month recovery", "1-2 years"). This module's OWN
# validate_no_invented_numbers() below does NOT use this - none of its
# own fields (summary/what_changed/card_tailwind/card_headwind/what_
# would_change/drivers[].sentence) ask the AI for a timing phrase, so
# masking would only ever hide a genuine invented number there; kept
# here anyway as the one shared regex every OTHER validator that DOES
# have a timing field imports, rather than each defining its own copy.
# industries_ai_engine.py and temp_setback_ai_engine.py (V1) were
# checked too - neither has a timing-style field either (see TASK 131
# PART A's own report for the full list).
_TIME_UNIT_WORDS = ("days", "day", "weeks", "week", "months", "month",
                     "quarters", "quarter", "years", "year", "yrs", "yr")
_TIME_UNIT_PATTERN = "|".join(_TIME_UNIT_WORDS)
# TASK 131 FIX (Director-directed, owner-approved, 31 Dec 2026): a
# range can join its two numbers with a hyphen/en-dash/em-dash
# ("12-18 months") OR with the WORD "to"/"or"/"and" ("6 to 12
# months", "6 or 12 months", "between 6 and 12 months"), spaced or
# hyphenated ("6-to-12 months"). "between " is an optional prefix on
# the FIRST number only (harmless to also match/mask when absent).
# Both branches require the SAME thing at the end - a time unit
# immediately after the (optional second) number - so "6 to 12 per
# cent"/"between 6 and 12 stores" still don't match at all (no number
# in them is ever immediately followed by a real time unit), and a
# bare "18%"/"18m"/"$18"/"18 per share" still never matches either.
_TIME_SPAN_JOIN_PATTERN = r"(?:\s*[-\u2013\u2014]\s*|[-\s]+(?:to|or|and)[-\s]+)"
_TIME_SPAN_RE = re.compile(
    rf"(?<!\d)(?:\bbetween\s+)?-?\d+(?:\.\d+)?(?:{_TIME_SPAN_JOIN_PATTERN}-?\d+(?:\.\d+)?)?"
    rf"[-\s]+(?:{_TIME_UNIT_PATTERN})\b",
    re.IGNORECASE)


def _strip_thousands_commas(text):
    """TASK 105B (Director-directed, urgent, fix round 2): a thousands
    separator ("4,321.50", "12,500") splits a number mid-token for
    _NUMBER_RE, which has no notion of grouping - "4,321.50" read as
    two tokens ("4" and "321.50") rejects a well-formed commentary
    that simply formats a price the normal way. Strips every comma
    that sits between a digit and exactly three digits (a genuine
    thousands group, never a comma used as ordinary punctuation,
    which never has a digit immediately before it) so both the
    prompt scan and the output check see one real number either
    way."""
    return _THOUSANDS_COMMA_RE.sub("", text or "")


def _days_between(d1, d2):
    """d1, d2: date or datetime.date. Returns (d1 - d2).days, always
    comparing calendar dates only (callers pass date, never datetime,
    to avoid a timezone-dependent off-by-one)."""
    return (d1 - d2).days


def _title_key(title):
    return (title or "").strip().lower()


# ----------------------------------------------------------------------
# Output-shape / anti-hallucination validation (TASK 104-adjacent idea,
# new here: this codebase has no prior JSON-schema-validated AI output
# pattern, so this is written from scratch - see TASK 105's own
# investigation report for confirmation no such precedent existed).
# ----------------------------------------------------------------------

def validate_commentary_shape(ai_output):
    """Strict shape check for the one JSON object the AI returns each
    refresh (label/summary/what_changed/drivers/removed_drivers/
    card_tailwind/card_headwind/what_would_change). Returns (True, None)
    or (False, "<reason>") - never raises. A caller gets a plain bool
    plus a reason to log; it must NOT use any field of a failed
    output, and must keep whatever text it already had."""
    if not isinstance(ai_output, dict):
        return False, "not a JSON object"

    if ai_output.get("label") not in LABELS:
        return False, "label missing or not one of tailwind/neutral/headwind"

    for key, max_words in (("summary", 80), ("what_changed", 40)):
        v = ai_output.get(key)
        if not isinstance(v, str) or not v.strip():
            return False, f"{key} missing or empty"
        if len(v.split()) > max_words:
            return False, f"{key} exceeds {max_words} words"

    for key in ("card_tailwind", "card_headwind"):
        v = ai_output.get(key)
        if not isinstance(v, str) or not v.strip():
            return False, f"{key} missing or empty"
        if len(v.split()) > 12:
            return False, f"{key} exceeds 12 words"

    # TASK 125 PART B (Director-directed, urgent, 28 Dec 2026): the
    # system prompt never told the model a specific count for this
    # field (its own schema was an unbounded array), so a model
    # returning 4-5 items wasn't "wrong" by anything it was told - the
    # fix is in two places: _SYSTEM_PROMPT now states "exactly 2 or 3
    # short items" so the model is told the limit going forward, and
    # here, where an over-long but otherwise-valid list is TRUNCATED
    # to the first 3 (mutating ai_output in place) rather than
    # rejected outright - a genuinely too-short list (<2) still
    # rejects, and the rejection reason now carries the actual count
    # so every existing "... rejected: {reason}" log call site shows
    # it automatically.
    wwc = ai_output.get("what_would_change")
    if not isinstance(wwc, list):
        return False, "what_would_change must be a list of strings"
    if not all(isinstance(x, str) and x.strip() for x in wwc):
        return False, "what_would_change items must be non-empty strings"
    if len(wwc) > 3:
        wwc = wwc[:3]
        ai_output["what_would_change"] = wwc
    if len(wwc) < 2:
        return False, f"what_would_change must be at least 2 items (got {len(wwc)})"

    drivers = ai_output.get("drivers")
    if not isinstance(drivers, list):
        return False, "drivers must be a list"
    for d in drivers:
        ok, reason = _validate_driver_shape(d)
        if not ok:
            return False, f"drivers: {reason}"

    removed = ai_output.get("removed_drivers", [])
    if not isinstance(removed, list):
        return False, "removed_drivers must be a list"
    for r in removed:
        if not isinstance(r, dict) or not (r.get("title") or "").strip() \
                or not (r.get("reason") or "").strip():
            return False, "removed_drivers: each entry needs title and reason"
        if not isinstance(r.get("source_ids", []), list):
            return False, "removed_drivers: source_ids must be a list"

    return True, None


def _validate_driver_shape(d):
    if not isinstance(d, dict):
        return False, "each driver must be an object"
    if not (d.get("title") or "").strip():
        return False, "driver missing title"
    if not (d.get("sentence") or "").strip():
        return False, "driver missing sentence"
    if d.get("direction") not in DIRECTIONS:
        return False, f"driver '{d.get('title')}' has an invalid direction"
    if d.get("strength") not in STRENGTHS:
        return False, f"driver '{d.get('title')}' has an invalid strength"
    if d.get("type") not in DRIVER_TYPES:
        return False, f"driver '{d.get('title')}' has an invalid type"
    if not isinstance(d.get("source_ids", []), list):
        return False, f"driver '{d.get('title')}' source_ids must be a list"
    # TASK 107 (Industries, 19 Dec 2026) addition: "universes" - which
    # of an entity's own universes this driver applies to ("all", or a
    # list of universe identifiers the caller defines - driver_engine
    # itself stays entity-agnostic and never hardcodes a universe
    # list). Entirely OPTIONAL: TASK 105's own commodity drivers never
    # set it, and absence here is never an error - merge_drivers()
    # treats a missing "universes" as "all" when it stores a driver.
    universes = d.get("universes", "all")
    if universes != "all" and not (isinstance(universes, list) and all(isinstance(u, str) and u for u in universes)):
        return False, f"driver '{d.get('title')}' has an invalid universes value"
    return True, None


def allowed_numbers_from_prompt(system_prompt, user_prompt):
    """TASK 105B (Director-directed, urgent, item 2): validate_no_
    invented_numbers()'s own allowed-numbers list should be every
    numeric token that's ALREADY in the prompt actually sent to the
    model (system + user text - this naturally covers headline
    figures and price stats, since those are embedded verbatim in the
    user prompt text, as well as plain prompt language like "Position
    in 10-year range" or "last 30 days" that a caller never thought to
    allow explicitly), plus every calendar year 1990-2100 (a model
    correctly writing "since 2023" is reasoning from a date, not
    inventing a fact) and, for every number found, its nearest whole-
    number rounding (a model paraphrasing "6.3%" as "6%" is rounding,
    not inventing). Before this, each caller hand-picked a narrow
    subset of "the facts" and over-rejected ordinary phrasing that
    happened to reuse a number already in front of the model. Shared
    by every AI feature whose output driver_engine validates
    (Commodities, Industries) so one fix covers both.

    TASK 124 PART F (Director-directed, urgent, 27 Dec 2026): whole-
    number rounding alone still rejected ordinary 1- and 2-decimal
    rounding ("copper: number not in input: 1.1" - the real input was
    something like 1.13; "brent_oil: number not in input: 4.9" - real
    input ~4.87) - a model writing a figure to fewer decimal places
    than the source data is rounding, the same category this
    function already excuses for whole numbers, just finer-grained.
    Also allow each number rounded to 1 and 2 decimal places.

    TASK 125 (Director-directed, urgent, 28 Dec 2026): a prompt stating
    "1-month change: -4.9%" is itself a signed number (_NUMBER_RE
    captures the sign), but a model restating it in prose naturally
    drops the sign in favor of a direction word - "down 4.9%", "fell
    4.9%" - leaving a POSITIVE 4.9 nowhere in the signed allowlist
    ("number not in input: 4.9" against real log evidence: copper
    "down 1.1%", brent_oil "down 4.9%", silver "down 44.5%", wheat
    2.9, sugar 6.8 - all real prompt figures the model correctly
    restated, unsigned, after its own "down"/"fell" wording already
    carried the sign). Also allow the absolute value of each number
    (and ITS OWN 0/1/2-decimal roundings) - never touching the
    existing tolerance or small-integer rule, which stay exactly as
    they are."""
    combined = _strip_thousands_commas((system_prompt or "") + " " + (user_prompt or ""))
    raw = [float(m) for m in _NUMBER_RE.findall(combined)]
    allowed = set(raw)
    allowed.update(round(n) for n in raw)
    allowed.update(round(n, 1) for n in raw)
    allowed.update(round(n, 2) for n in raw)
    allowed.update(abs(n) for n in raw)
    allowed.update(round(abs(n)) for n in raw)
    allowed.update(round(abs(n), 1) for n in raw)
    allowed.update(round(abs(n), 2) for n in raw)
    allowed.update(float(y) for y in _PROMPT_YEAR_RANGE)
    return list(allowed)


def validate_no_invented_numbers(ai_output, allowed_numbers, tolerance=0.01):
    """Every numeric token appearing in any free-text field (summary,
    what_changed, card_tailwind, card_headwind, what_would_change
    items, and each driver's own sentence) must be within `tolerance`
    (relative, default 1%) of some number in `allowed_numbers` - the
    actual facts handed to the model this refresh (current price, 1M/
    1Y/range-position percentages, and any numbers appearing verbatim
    in the headlines supplied). A bare small integer (0-3) is always
    allowed without a match, since models routinely write "a second
    mine" or "three refiners" as ordinary language, not a claimed fact.
    Returns (True, None) or (False, "<the rejected number> (in: \"<the
    sentence it appeared in>\")") - TASK 124 PART F (Director-directed,
    urgent, 27 Dec 2026): the number alone was too little to judge a
    rejection by; the containing sentence is now included so the next
    rejection can be judged without re-running the batch to find it.

    TASK 142 PART B (Director-directed, owner-approved, 2 Jan 2027):
    the comparison is sign-insensitive - the AI output's number is
    allowed if its ABSOLUTE VALUE matches an allowed number's own
    absolute value within tolerance. Root cause this fixes (live
    logs, 2 Jan 02:15 UTC): UPS rejected "-50.9" ("the gap between its
    -50.9% and the peers' +8.8%") when the prompt only ever stated the
    figure as a positive 50.9 (a fall) - a model restating a drop with
    its own sign convention is restating the same fact, not inventing
    a new one. Tolerance and the small-integer rule are otherwise
    unchanged."""
    allowed = list(allowed_numbers or [])
    texts = [
        ai_output.get("summary", ""), ai_output.get("what_changed", ""),
        ai_output.get("card_tailwind", ""), ai_output.get("card_headwind", ""),
    ]
    texts.extend(ai_output.get("what_would_change") or [])
    for d in (ai_output.get("drivers") or []):
        if isinstance(d, dict):
            texts.append(d.get("sentence", ""))

    for text in texts:
        for match in _NUMBER_RE.findall(_strip_thousands_commas(text)):
            n = float(match)
            if 0 <= n <= 3 and n == int(n):
                continue
            if not any(abs(abs(n) - abs(a)) <= max(tolerance * abs(a), tolerance) for a in allowed):
                return False, f'{match} (in: "{text.strip()}")'
    return True, None


# TASK 139 PART B (Director-directed, owner-approved, 31 Dec 2026) -
# shared home for "a scaled, unit-suffixed figure ('$1.75 billion',
# '23.6bn') must be checked at its REAL magnitude, never at its own
# bare leading digits" - moved here from temp_setback_v2_ai_engine.py
# (TASK 127/129's own original home) so temp_setback_ai_engine.py (V1)
# can reuse the EXACT same logic rather than a second copy, per the
# Director's own instruction. temp_setback_v2_ai_engine.py keeps its
# own _allowed_numbers_and_scaled()/_validate_no_invented_numbers()
# names (existing tests call them directly on that module) - both are
# now thin wrappers around the shared functions below.
SCALE_SUFFIXES = {
    "billion": 1_000_000_000, "bn": 1_000_000_000,
    "million": 1_000_000, "m": 1_000_000,
    "thousand": 1_000, "k": 1_000,
}
# Longest-name-first so "billion"/"million"/"thousand" each match in
# full before the regex could instead stop at a shorter alternative.
SCALE_WORD_PATTERN = "|".join(sorted(SCALE_SUFFIXES, key=len, reverse=True))
SCALED_NUMBER_RE = re.compile(
    rf"(?<!\d)({_MINUS_SIGN_CONTEXT}\d+(?:\.\d+)?)\s*({SCALE_WORD_PATTERN})\b", re.IGNORECASE)


def mask_scaled_numbers(text):
    """Replaces every scale-suffixed number ("23.6bn") with blanks of
    the same length, so allowed_numbers_from_prompt()'s own plain-
    number scan (which has no notion of a scale suffix) can never pick
    up the bare "23.6" inside "23.6bn" as an unconditionally allowed
    plain number - that bare digit string means something 1-billion-
    times smaller than what it's actually part of, and must be
    validated at its real scale (see find_invented_number_in_texts()
    below), never treated as interchangeable with it."""
    return SCALED_NUMBER_RE.sub(lambda m: " " * len(m.group(0)), text or "")


def allowed_numbers_and_scaled(system_prompt, user_prompt):
    """Returns (allowed_numbers, allowed_scaled_values):
    - allowed_numbers: this module's own shared extraction, run on the
      prompt with every scale-suffixed number MASKED OUT first - so a
      bare, unitless figure in the AI's own output is checked against
      ONLY what the prompt actually stated bare (never against a
      scale-suffixed figure's own leading digits).
    - allowed_scaled_values: the REAL (scaled) value of every scale-
      suffixed number actually in the prompt, for find_invented_
      number_in_texts()'s own scale-aware check below to match the
      AI's own "23.6bn"-style figures against, at their real
      magnitude. Also includes every PLAIN number already in the
      prompt with abs >= 1,000 (a real magnitude, never a small
      count/index) - a model writing "1.4bn" for a raw 1,412,000,000
      anywhere in the prompt is restating a fact, not inventing one."""
    combined = (system_prompt or "") + " " + (user_prompt or "")
    masked_system = mask_scaled_numbers(system_prompt)
    masked_user = mask_scaled_numbers(user_prompt)
    allowed_numbers = allowed_numbers_from_prompt(masked_system, masked_user)
    allowed_scaled_values = [
        float(m.group(1)) * SCALE_SUFFIXES[m.group(2).lower()]
        for m in SCALED_NUMBER_RE.finditer(combined)
    ]
    allowed_scaled_values += [n for n in allowed_numbers if abs(n) >= 1000]
    return allowed_numbers, allowed_scaled_values


def find_invented_number_in_texts(texts, allowed_numbers, allowed_scaled_values=None, tolerance=0.01):
    """The shared scaled-then-bare number scan every unit-aware
    validator (V2, now V1 too) runs over its own list of free-text
    fields: a scale-suffixed figure ("23.6bn") is checked against
    `allowed_scaled_values` at its real magnitude, with the matched
    span masked out of a working copy of the text before the ordinary
    bare-number scan (against `allowed_numbers`) runs on what's left -
    so a genuinely bare, unitless figure that was only ever given in
    the prompt at scale ("23.6bn") still correctly fails. A caller
    with its own additional masking need (e.g. temp_setback_v2_ai_
    engine.py's time-span masking for its recovery_signals.expected_
    timing field) applies that to each text BEFORE calling this -
    this function only ever does the scaled/bare number scan itself.

    TASK 142 PART B (Director-directed, owner-approved, 2 Jan 2027):
    both comparisons below are sign-insensitive, same reasoning as
    validate_no_invented_numbers()'s own identical fix - a number's
    absolute value matching an allowed value's absolute value within
    tolerance is enough; tolerance and the small-integer rule are
    otherwise unchanged.

    Returns (True, None) or (False, "<match> (in: \"<text>\")")."""
    allowed = list(allowed_numbers or [])
    allowed_scaled = list(allowed_scaled_values or [])
    for text in texts:
        text = text or ""
        masked = text
        for match in SCALED_NUMBER_RE.finditer(text):
            raw_n = float(match.group(1))
            scale = SCALE_SUFFIXES[match.group(2).lower()]
            scaled_n = raw_n * scale
            if not any(abs(abs(scaled_n) - abs(a)) <= max(tolerance * abs(a), tolerance) for a in allowed_scaled):
                return False, f'{match.group(0)} (in: "{text.strip()}")'
            start, end = match.span()
            masked = masked[:start] + " " * (end - start) + masked[end:]
        for match in _NUMBER_RE.findall(_strip_thousands_commas(masked)):
            n = float(match)
            if 0 <= n <= 3 and n == int(n):
                continue
            if not any(abs(abs(n) - abs(a)) <= max(tolerance * abs(a), tolerance) for a in allowed):
                return False, f'{match} (in: "{text.strip()}")'
    return True, None


_REASON_NUMBER_RE = re.compile(
    rf"^invented number: {_MINUS_SIGN_CONTEXT}(\d+(?:\.\d+)?)\s*({SCALE_WORD_PATTERN})?\s*\(in:",
    re.IGNORECASE)


def closest_headline_match(reason, headlines):
    """TASK 139 PART B item 3 (Director-directed, owner-approved, 31
    Dec 2026), moved here from temp_setback_ai_engine.py by TASK 142
    PART B item 4 (Director-directed, owner-approved, 2 Jan 2027) so
    cyclical_gems_ai_engine.py/industries_ai_engine.py can reuse it
    too - no second copy anywhere. For an "invented number: ..."
    rejection (the only kind with an actual number to look for - a
    shape/source-id rejection returns "" here, unchanged), finds
    whichever headline's own title contains a number (bare or scale-
    suffixed, e.g. "$1.75 billion") numerically closest to the
    rejected figure, so a future rejection like CPRT's real 31 Dec
    2026 "invented number: 1.75" can be diagnosed straight from the
    log line - no batch re-run needed to find which headline (if any)
    the AI was likely drawing from. Diagnostic only: never affects
    accept/reject, never changes `reason` itself. Returns " - closest
    headline match: [<id>] <title>" or " - closest headline match:
    none found" (when the reason IS an invented-number rejection but
    no headline title contains any number at all), or "" for any
    other rejection kind."""
    m = _REASON_NUMBER_RE.match(reason or "")
    if not m:
        return ""
    raw_n = float(m.group(1))
    scale_word = m.group(2)
    target = raw_n * SCALE_SUFFIXES[scale_word.lower()] if scale_word else raw_n
    best_headline, best_diff = None, None
    for h in headlines or []:
        title = h.get("title") or ""
        candidates = [float(sm.group(1)) * SCALE_SUFFIXES[sm.group(2).lower()]
                      for sm in SCALED_NUMBER_RE.finditer(title)]
        masked_title = mask_scaled_numbers(title)
        candidates += [float(bm) for bm in _NUMBER_RE.findall(_strip_thousands_commas(masked_title))]
        for c in candidates:
            diff = abs(c - target)
            if best_diff is None or diff < best_diff:
                best_diff, best_headline = diff, h
    if best_headline is None:
        return " - closest headline match: none found"
    return f" - closest headline match: [{best_headline.get('id')}] {best_headline.get('title')}"


def validate_source_ids(ai_output, allowed_source_ids):
    """Every source id cited anywhere (each driver's source_ids, each
    removed_drivers entry's source_ids) must be one of the ids of the
    headlines actually supplied this refresh. An invented id anywhere
    rejects the WHOLE output (the caller keeps last-good text) -
    distinct from a single driver's own add/strength-change being
    rejected for lacking ANY source at all (see merge_drivers()):
    this check is about a source id that doesn't exist, not one that's
    simply missing. Returns (True, None) or (False, "<the bad id>")."""
    allowed = set(allowed_source_ids or [])
    for d in (ai_output.get("drivers") or []):
        for sid in (d.get("source_ids") or []):
            if sid not in allowed:
                return False, sid
    for r in (ai_output.get("removed_drivers") or []):
        for sid in (r.get("source_ids") or []):
            if sid not in allowed:
                return False, sid
    return True, None


# ----------------------------------------------------------------------
# TASK 122 (Director-directed, urgent, 27 Dec 2026) Part B - word-limit
# fixes shared by commodities_engine.py and industries_ai_engine.py.
#
# Root cause confirmed by reading the code: neither module's prompt (nor
# this module's own validate_commentary_shape() above/industries' own
# _validate_explanation_shape()) ever TOLD the model the 80/40/12(/25 for
# industries' universe_notes) word limits it is silently held to - the
# model had no idea they existed, wrote naturally-long prose, and every
# live batch result was thrown away wholesale ("0 ok, 22 failed" on
# Commodities, 27 Dec 02:00 UTC - every single failure "what_changed
# exceeds 40 words"). Fix, two parts:
#   B1 (each caller's own prompt/schema): state a LOWER target than the
#      hard limit in the prompt text itself (done in commodities_
#      engine.py's/industries_ai_engine.py's own _SYSTEM_PROMPT/_user_
#      prompt() - this module has no prompt of its own to edit).
#   B2 (trim_text_to_word_limit() below): an ingest-time safety net for
#      whatever still comes back over the HARD limit despite B1 - trims
#      down to the last complete sentence that still fits, rather than
#      rejecting outright, UNLESS the overage is too large (>25%) or no
#      sentence boundary exists within the limit at all, in which case
#      it's left unchanged for the caller's own existing shape validator
#      to reject exactly as before.
# ----------------------------------------------------------------------

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
TRIM_OVER_LIMIT_ALLOWED_PCT = 0.25


def trim_text_to_word_limit(text, hard_limit):
    """Returns (new_text, trimmed: bool, reject_reason: str or None).

      - (text, False, None)        - already within `hard_limit` words;
                                      nothing to do.
      - (trimmed_text, True, None) - over by at most TRIM_OVER_LIMIT_
                                      ALLOWED_PCT and a complete-sentence
                                      boundary exists within the limit -
                                      `trimmed_text` is that boundary's
                                      text (itself <= hard_limit words).
      - (text, False, "<reason>")  - over by more than that, or with no
                                      complete-sentence boundary within
                                      the limit at all - left UNCHANGED;
                                      the caller's own shape validator
                                      rejects it exactly as before, now
                                      with this reason available to log.

    Never mutates its argument, never raises. `hard_limit` is the
    field's own HARD validator limit (e.g. 40 for what_changed) - never
    the lower prompt-stated target (B1), which is only ever a hint to
    the model, not itself enforced here."""
    text = text or ""
    words = text.split()
    n = len(words)
    if n <= hard_limit:
        return text, False, None

    over_pct = (n - hard_limit) / float(hard_limit)
    if over_pct > TRIM_OVER_LIMIT_ALLOWED_PCT:
        return text, False, (f"{n} words is {over_pct * 100:.0f}% over the {hard_limit}-word "
                              f"limit (> {int(TRIM_OVER_LIMIT_ALLOWED_PCT * 100)}% - rejected, not trimmed)")

    sentences = _SENTENCE_SPLIT_RE.split(text.strip())
    kept, count = [], 0
    for s in sentences:
        s_words = len(s.split())
        if count + s_words > hard_limit:
            break
        kept.append(s)
        count += s_words
    if not kept:
        return text, False, (f"{n} words over the {hard_limit}-word limit with no complete "
                              "sentence fitting within it - rejected, not trimmed")
    return " ".join(kept), True, None


_WORD_LIMIT_REJECTION_RE = re.compile(r"exceeds\s+\d+\s+words")


def is_word_limit_rejection_error(error_text):
    """True if `error_text` (one stored commodities_store/industries_
    store refresh_runs row's own error string) is the "field exceeds
    its hard word limit" rejection validate_commentary_shape()/
    industries_ai_engine._validate_explanation_shape() raise (e.g.
    "what_changed exceeds 40 words", "universe_notes[usa] exceeds 25
    words"). Used by both features' own _retries_exhausted() to
    exclude this failure class from the 7-day retry cap (TASK 122 Part
    B3): a word-limit rejection is a prompt/validator-shape problem
    this task's own B1/B2 fix now prevents going forward, never
    evidence that the model's underlying facts/content were wrong -
    so, unlike a genuinely different rejection reason, it should never
    burn one of a commodity/industry's own limited weekly retry
    attempts. Deliberately a wide substring/regex match with NO
    deploy-cutoff date, unlike TASK 119's own schema-bug carve-out
    (_attempt_predates_task114_fix(), commodities_engine.py/
    industries_ai_engine.py) - a word-limit rejection is equally
    "not a real content problem" whether it happened before or after
    this fix deployed, so excluding every one of them, past or future,
    is the correct policy, not a transitional one."""
    return bool(_WORD_LIMIT_REJECTION_RE.search(error_text or ""))


def validate_commentary(ai_output, allowed_numbers, allowed_source_ids):
    """The single entry point a caller should run on a freshly parsed
    AI JSON response before touching ANY of its fields. Runs all three
    checks in order (shape, source ids, invented numbers) and returns
    (True, None) the instant one passes all three, else (False,
    "<reason>") on the first failure. On False, the caller must keep
    every field of its last good state unchanged - this output is
    void, not partially usable."""
    ok, reason = validate_commentary_shape(ai_output)
    if not ok:
        return False, reason
    ok, bad_id = validate_source_ids(ai_output, allowed_source_ids)
    if not ok:
        return False, f"unknown source id: {bad_id}"
    ok, bad_num = validate_no_invented_numbers(ai_output, allowed_numbers)
    if not ok:
        return False, f"number not in input: {bad_num}"
    return True, None


# ----------------------------------------------------------------------
# Driver lifecycle (section 4's own rules).
# ----------------------------------------------------------------------

def merge_drivers(old_drivers, ai_drivers, removed_drivers, allowed_source_ids, today):
    """Applies one refresh's AI-proposed driver changes on top of
    `old_drivers` (this entity's current stored list), returning
    (new_drivers, log_entries). `today`: a date (not datetime).

    `ai_drivers` is the AI's CURRENT top-ranked pick of what matters
    now - NOT an exhaustive re-statement of every driver that still
    exists. A driver simply absent from this refresh's `ai_drivers` is
    left untouched (not dropped): the spec requires every removal to
    carry a reason ("Every change is logged with date, reason and
    source"), so the ONLY ways a driver disappears are (a) an explicit
    entry in `removed_drivers`, (b) the 90-day recent-driver auto-drop,
    or (c) the capacity rule below - never silent omission from a
    top-4 ranking.

    Order of operations, each independently logged:
      1. Auto-expire: a "recent" driver whose last_supported is more
         than RECENT_AUTO_DROP_DAYS old is dropped outright.
      2. Long-term staleness: a "long_term" driver whose last_supported
         is more than LONG_TERM_CONFIRM_DAYS old is EITHER reconfirmed
         (if `ai_drivers` mentions it again - last_supported refreshed
         to `today`, no source required, matching "may stay without
         fresh news") OR dropped (if `removed_drivers` names it) OR,
         if the AI's output does neither, left unchanged but logged as
         awaiting confirmation (never silently dropped - the spec says
         the AI "must confirm or remove it", not that code may delete
         it on the AI's behalf).
      3. Explicit removals (`removed_drivers`): dropped if the title
         matches a surviving driver, regardless of source - a reason
         is always required (enforced by validate_commentary_shape()
         before this function is ever called) and a source id is
         additionally required UNLESS the driver already became
         eligible for removal under step 1/2's own automatic timers
         (i.e. no NEW source is demanded just to confirm what a timer
         already allows).
      4. New drivers (title not matched to any surviving driver):
         added only when `source_ids` is non-empty and every id is in
         `allowed_source_ids`; added as "recent", refresh_support_count=1.
      5. Strength changes on a matched, surviving driver: applied only
         under the same source condition as #4; otherwise the old
         strength is kept.
      6. Re-support: a matched, surviving driver whose direction/
         strength is UNCHANGED this refresh has its last_supported
         bumped to `today`, and, if "recent", refresh_support_count+=1
         - promoted to "long_term" once that count reaches
         PROMOTE_AFTER_REFRESHES.
      7. Capacity: if a direction (tailwind/headwind) now holds more
         than MAX_ACTIVE_PER_DIRECTION drivers, the weakest/stalest
         excess is dropped (logged with its reason), so "keep 2-4
         tailwinds and 2-4 headwinds" is always satisfiable without
         ever treating an AI's silent omission as a removal."""
    log = []
    by_title = {_title_key(d["title"]): dict(d) for d in (old_drivers or [])}
    ai_by_title = {_title_key(d["title"]): d for d in (ai_drivers or [])}
    removed_by_title = {_title_key(r["title"]): r for r in (removed_drivers or [])}
    allowed = set(allowed_source_ids or [])

    def _has_valid_source(source_ids):
        ids = [s for s in (source_ids or []) if s in allowed]
        return len(ids) > 0

    # 1. Recent auto-expire.
    for key, d in list(by_title.items()):
        if d["type"] == "recent" and _days_between(today, _parse(d["last_supported"])) > RECENT_AUTO_DROP_DAYS:
            log.append(f"auto-dropped '{d['title']}' - recent driver unsupported for "
                       f"more than {RECENT_AUTO_DROP_DAYS} days")
            del by_title[key]

    # 2. Long-term staleness.
    for key, d in list(by_title.items()):
        if d["type"] != "long_term":
            continue
        stale = _days_between(today, _parse(d["last_supported"])) > LONG_TERM_CONFIRM_DAYS
        if not stale:
            continue
        if key in ai_by_title:
            d["last_supported"] = today.isoformat()
            log.append(f"reconfirmed long-term driver '{d['title']}' (180+ days stale)")
        elif key in removed_by_title:
            log.append(f"removed long-term driver '{d['title']}' (180+ days stale) - "
                       f"reason: {removed_by_title[key]['reason']}")
            del by_title[key]
        else:
            log.append(f"'{d['title']}' is a long-term driver past {LONG_TERM_CONFIRM_DAYS} "
                       f"days with no fresh support - awaiting the AI's confirm-or-remove")

    # 3. Explicit removals not already handled by step 2.
    for key, r in removed_by_title.items():
        if key not in by_title:
            continue
        d = by_title[key]
        already_eligible = (
            d["type"] == "recent" and _days_between(today, _parse(d["last_supported"])) > RECENT_AUTO_DROP_DAYS
        ) or (
            d["type"] == "long_term" and _days_between(today, _parse(d["last_supported"])) > LONG_TERM_CONFIRM_DAYS
        )
        if already_eligible or _has_valid_source(r.get("source_ids")):
            log.append(f"removed '{d['title']}' - reason: {r['reason']}")
            del by_title[key]
        else:
            log.append(f"rejected removal of '{d['title']}' - no dated source supplied "
                       f"and the driver isn't yet past its automatic timer")

    # 4/5/6. New drivers, strength changes, re-support.
    for key, ad in ai_by_title.items():
        if key not in by_title:
            if _has_valid_source(ad.get("source_ids")):
                by_title[key] = {
                    "title": ad["title"], "sentence": ad["sentence"],
                    "direction": ad["direction"], "strength": ad["strength"],
                    "type": "recent", "first_seen": today.isoformat(),
                    "last_supported": today.isoformat(),
                    "source_ids": list(ad.get("source_ids") or []),
                    "refresh_support_count": 1,
                    "universes": ad.get("universes", "all"),
                }
                log.append(f"added new driver '{ad['title']}'")
            else:
                log.append(f"rejected new driver '{ad['title']}' - no dated source supplied")
            continue

        d = by_title[key]
        if ad["strength"] != d["strength"]:
            if _has_valid_source(ad.get("source_ids")):
                log.append(f"changed strength of '{d['title']}' from {d['strength']} to {ad['strength']}")
                d["strength"] = ad["strength"]
                d["sentence"] = ad["sentence"]
                d["last_supported"] = today.isoformat()
                d["source_ids"] = list(ad.get("source_ids") or [])
                d["universes"] = ad.get("universes", d.get("universes", "all"))
                if d["type"] == "recent":
                    d["refresh_support_count"] = d.get("refresh_support_count", 0) + 1
            else:
                log.append(f"rejected strength change of '{d['title']}' - no dated source supplied")
                continue
        else:
            d["sentence"] = ad["sentence"]
            d["last_supported"] = today.isoformat()
            if ad.get("source_ids"):
                d["source_ids"] = list(ad["source_ids"])
            d["universes"] = ad.get("universes", d.get("universes", "all"))
            if d["type"] == "recent":
                d["refresh_support_count"] = d.get("refresh_support_count", 0) + 1
            log.append(f"re-supported '{d['title']}'")

        if d["type"] == "recent" and d.get("refresh_support_count", 0) >= PROMOTE_AFTER_REFRESHES:
            d["type"] = "long_term"
            log.append(f"promoted '{d['title']}' to long-term "
                       f"(supported in {PROMOTE_AFTER_REFRESHES} refreshes)")

    # 7. Capacity cap per direction.
    for direction in DIRECTIONS:
        active = [d for d in by_title.values() if d["direction"] == direction]
        if len(active) <= MAX_ACTIVE_PER_DIRECTION:
            continue
        _strength_rank = {"weak": 0, "medium": 1, "strong": 2}
        active.sort(key=lambda d: (_strength_rank.get(d["strength"], 0), d["last_supported"]))
        for d in active[:len(active) - MAX_ACTIVE_PER_DIRECTION]:
            log.append(f"dropped '{d['title']}' - {direction} capped at {MAX_ACTIVE_PER_DIRECTION} active drivers")
            del by_title[_title_key(d["title"])]

    return list(by_title.values()), log


def _parse(date_str):
    import datetime
    return datetime.date.fromisoformat(date_str)


# ----------------------------------------------------------------------
# Label stability (section 3's own rules).
# ----------------------------------------------------------------------

def decide_label(label_state, ai_label, has_dated_source, today, price=None):
    """One refresh's label decision. `label_state`: this entity's
    current stored state (see module docstring) - `label` is None
    exactly when nothing has ever been confirmed yet (a brand-new
    commodity/industry with an empty `history`), never "neutral" as a
    placeholder (TASK 105 Director fix, 19 Dec 2026: an unset label
    must never be presented as a real "Neutral" call, and conflating
    the two forced every new entity to sit through 2 weeks of a label
    it never actually earned). `ai_label`: what the AI judges the
    label should be THIS refresh. `has_dated_source`: True only if the
    AI backed a DIFFERENT label with at least one valid, dated source
    from this refresh's headlines (checked by the caller via validate_
    source_ids() against whatever source ids the AI attached to its
    label reasoning). `today`: a date. `price`: the entity's price
    that day, recorded into history only when a change is actually
    confirmed.

    Returns (new_label_state, changed: bool, log_entries: list).

    Rules, exactly as specced: a label change needs a dated source AND
    the SAME new label proposed in two consecutive weekly runs - the
    first week only saves it as "pending" (never shown); the AI can
    never move the label on price action alone, since this function
    takes no price-delta input at all - only `ai_label` (the AI's
    judgement) and `has_dated_source` (an evidence check the caller
    must perform BEFORE calling this). The ONE exception to the two-
    week rule: establishing the very FIRST label (label is None, no
    history) needs only one dated source, applied immediately - there
    is no prior confirmed call to stability-guard against a single
    noisy refresh flipping, so that protection doesn't yet apply.
    Every later CHANGE still needs the full two-consecutive-runs rule."""
    current = label_state.get("label")
    pending = label_state.get("pending_label")
    history = list(label_state.get("history", []))
    log = []

    if current is None:
        if not has_dated_source:
            log.append(f"first label '{ai_label}' not applied - no dated source supplied "
                       f"this refresh - staying unset")
            return dict(label_state), False, log
        new_history = history + [{"label": ai_label, "date": today.isoformat(), "price": price}]
        log.append(f"first label set to '{ai_label}' immediately (no prior confirmed label, "
                   f"one dated source is enough)")
        return (
            {"label": ai_label, "pending_label": None, "pending_since": None, "history": new_history},
            True, log,
        )

    if ai_label == current:
        if pending is not None:
            log.append(f"pending change to '{pending}' abandoned - label reasserted as '{current}'")
        return (
            {"label": current, "pending_label": None, "pending_since": None, "history": history},
            False, log,
        )

    if not has_dated_source:
        log.append(f"label change to '{ai_label}' rejected - no dated source supplied this refresh")
        return dict(label_state), False, log

    if pending == ai_label:
        new_history = history + [{"label": ai_label, "date": today.isoformat(), "price": price}]
        log.append(f"label changed to '{ai_label}' - confirmed in 2 consecutive weekly runs")
        return (
            {"label": ai_label, "pending_label": None, "pending_since": None, "history": new_history},
            True, log,
        )

    log.append(f"label change to '{ai_label}' saved as pending (first week) - not shown yet")
    return (
        {"label": current, "pending_label": ai_label, "pending_since": today.isoformat(), "history": history},
        False, log,
    )
