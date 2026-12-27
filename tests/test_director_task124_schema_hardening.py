"""
TASK 124 PART A (Director-directed, urgent, 27 Dec 2026) - every
Industries AI call was rejected by the API: "400 output_config.format.
schema: Empty schema ({}) that accepts any JSON value is not
supported" - industries_ai_engine._RESPONSE_SCHEMA's own "universes"
driver field was left as a bare {} (TASK 114's own deliberate choice
at the time, since structured outputs can't express a string-or-list
union as a plain type). Root cause confirmed by reading the schema
directly (industries_ai_engine.py ~line 654, before this task's fix).

FIX: "universes" is now a plain string ("all", or a comma-separated
list of universe ids) - the exact same "sentinel value instead of a
union type" pattern top100_engine.py's own _dimension_schema() v3 fix
already proved out in production (that file's own docstring: a prior
anyOf/union-type design hit the API's documented cap of 16 union-typed
parameters schema-wide and broke every batch - confirmed BEFORE
choosing this fix, not after). industries_ai_engine._normalize_driver_
universes() converts the AI's string back to "all" | list[str]
immediately after parsing, before any validation runs, so every
downstream reader (driver_engine._validate_driver_shape()/merge_
drivers(), industries_render.py) is completely unchanged.

This file's own PART A2 ask ("one test that walks EVERY structured-
output schema in the repo") is the main content here: a generic
recursive JSON-schema walker, run against every _RESPONSE_SCHEMA-
shaped constant/function this repo currently defines (commodities,
industries, temp_setback, temp_setback_v2 [+ its recovery-signal
schema], cyclical_gems, top100 [both schema_mode variants]) - fails on
any empty {} node, any object without "additionalProperties": false,
or any property without a concrete type (type/enum/anyOf/oneOf), and
separately counts every union-typed property (anyOf/oneOf/a "type"
array) against the API's own documented 16-per-schema cap.

ALL FIXTURES IN THIS FILE ARE SYNTHETIC - this sandbox has no outbound
network access.

Run: python3 tests/test_director_task124_schema_hardening.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task124_schema_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL
os.environ.pop("PRIVATE_UNIVERSES", None)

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


def _walk_schema(schema, path=""):
    """Returns (violations, union_type_count) for one schema node and
    everything nested under it. A "violation" is one of the three
    shapes this task's own PART A2 names: an empty {} node, an object
    missing additionalProperties: false, or a property with no
    concrete type at all (no type/enum/anyOf/oneOf)."""
    violations = []
    union_count = 0
    if not isinstance(schema, dict):
        return violations, union_count
    label = path or "<root>"
    if schema == {}:
        violations.append(f"{label}: empty schema {{}} (accepts any JSON value - rejected by the API)")
        return violations, union_count

    schema_type = schema.get("type")
    has_union = "anyOf" in schema or "oneOf" in schema or isinstance(schema_type, list)
    if has_union:
        union_count += 1
    if schema_type is None and "enum" not in schema and not has_union:
        violations.append(f"{label}: no concrete type (no type/enum/anyOf/oneOf)")

    if schema_type == "object":
        if schema.get("additionalProperties") is not False:
            violations.append(f"{label}: object missing additionalProperties: false")
        for key, sub in (schema.get("properties") or {}).items():
            sub_v, sub_u = _walk_schema(sub, f"{label}.{key}" if path else key)
            violations.extend(sub_v)
            union_count += sub_u
    elif schema_type == "array":
        items = schema.get("items")
        if items is not None:
            sub_v, sub_u = _walk_schema(items, f"{label}[]")
            violations.extend(sub_v)
            union_count += sub_u
    for key in ("anyOf", "oneOf"):
        for i, sub in enumerate(schema.get(key) or []):
            sub_v, sub_u = _walk_schema(sub, f"{label}.{key}[{i}]")
            violations.extend(sub_v)
            union_count += sub_u
    return violations, union_count


# API's own documented cap (top100_engine.py's own _dimension_schema()
# docstring, quoting the real production error this codebase already
# hit once): "too many parameters with union types... limit: 16".
_UNION_TYPE_CAP = 16


def _check_schema(name, schema):
    violations, union_count = _walk_schema(schema, "")
    check(f"{name}: no empty {{}} schema nodes",
          not any("empty schema" in v for v in violations))
    check(f"{name}: every object has additionalProperties: false",
          not any("additionalProperties" in v for v in violations))
    check(f"{name}: every property has a concrete type",
          not any("no concrete type" in v for v in violations))
    if violations:
        for v in violations:
            print(f"    - {v}")
    check(f"{name}: union-typed properties ({union_count}) are within the API's own "
          f"{_UNION_TYPE_CAP}-per-schema cap",
          union_count <= _UNION_TYPE_CAP)


print("PART A2: walk every structured-output schema in the repo")

import commodities_engine  # noqa: E402
_check_schema("commodities_engine._RESPONSE_SCHEMA", commodities_engine._RESPONSE_SCHEMA)

import industries_ai_engine  # noqa: E402
_check_schema("industries_ai_engine._RESPONSE_SCHEMA", industries_ai_engine._RESPONSE_SCHEMA)

import temp_setback_ai_engine  # noqa: E402
_check_schema("temp_setback_ai_engine._RESPONSE_SCHEMA", temp_setback_ai_engine._RESPONSE_SCHEMA)

import temp_setback_v2_ai_engine  # noqa: E402
_check_schema("temp_setback_v2_ai_engine._RESPONSE_SCHEMA", temp_setback_v2_ai_engine._RESPONSE_SCHEMA)
_check_schema("temp_setback_v2_ai_engine._RECOVERY_SIGNAL_SCHEMA",
              temp_setback_v2_ai_engine._RECOVERY_SIGNAL_SCHEMA)

import cyclical_gems_ai_engine  # noqa: E402
_check_schema("cyclical_gems_ai_engine._RESPONSE_SCHEMA", cyclical_gems_ai_engine._RESPONSE_SCHEMA)

import top100_engine  # noqa: E402
_check_schema("top100_engine._response_schema(schema_mode='legacy')",
              top100_engine._response_schema(schema_mode="legacy"))
_check_schema("top100_engine._response_schema(schema_mode='ticker_first')",
              top100_engine._response_schema(schema_mode="ticker_first"))

print()
print("PART A1: industries_ai_engine's own 'universes' fix round-trips correctly")

d1 = {"title": "t", "sentence": "s", "direction": "tailwind", "strength": "strong",
      "type": "long_term", "universes": "all", "source_ids": []}
industries_ai_engine._normalize_driver_universes([d1])
check("A1a: 'all' stays the literal string 'all' (never exploded into a 1-item list)",
      d1["universes"] == "all")

d2 = {"title": "t", "sentence": "s", "direction": "tailwind", "strength": "strong",
      "type": "long_term", "universes": "airlines,gold_miners", "source_ids": []}
industries_ai_engine._normalize_driver_universes([d2])
check("A1b: a comma-separated string becomes the equivalent list",
      d2["universes"] == ["airlines", "gold_miners"])

d3 = {"title": "t", "sentence": "s", "direction": "tailwind", "strength": "strong",
      "type": "long_term", "universes": "semiconductors, construction_engineering ",
      "source_ids": []}
industries_ai_engine._normalize_driver_universes([d3])
check("A1c: whitespace around comma-separated ids is stripped",
      d3["universes"] == ["semiconductors", "construction_engineering"])

import driver_engine  # noqa: E402
ok, reason = driver_engine._validate_driver_shape(d2)
check("A1d: after normalization, the SAME driver_engine._validate_driver_shape() "
      "(shared with commodities, never itself touched by this fix) accepts it",
      ok is True and reason is None)

ai_output = {
    "summary": "Semiconductor demand picks up on AI capex.", "what_changed": "AI capex accelerating.",
    "drivers": [{"title": "AI capex", "sentence": "Hyperscaler capex up.", "direction": "tailwind",
                 "strength": "strong", "type": "long_term", "universes": "semiconductors",
                 "source_ids": []}],
    "removed_drivers": [], "card_tailwind": "AI capex tailwind", "card_headwind": "Cyclical pricing risk",
    "universe_notes": {}, "cycle_or_lasting": {"type": "cycle", "sentence": "Capex cycles."},
    "what_could_end": ["A capex slowdown", "A pricing war among foundries"],
}
ok, reason = industries_ai_engine.validate_explanation(ai_output, allowed_numbers=[], allowed_source_ids=[])
check("A1e: validate_explanation() itself normalizes 'universes' before validating - "
      "a single-id string (no comma) passes, not rejected as an 'invalid universes value'",
      ok is True)
check("A1f: validate_explanation() mutated the driver's own 'universes' to the list shape",
      ai_output["drivers"][0]["universes"] == ["semiconductors"])


print()
print("=" * 70)
print(f"TASK 124 PART A RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
