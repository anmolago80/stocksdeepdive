"""
ai_client.py

Thin, fail-safe wrapper around the Anthropic API - the one place the
AI-readiness roadmap's Ask features (Phase 3+) call anthropic.Anthropic()
directly. Mirrors the fail-safe convention this codebase already uses
for its one existing AI call (build_compounder_data.py's optional
grammar/wording check on Company Potential text, which already runs on
ANTHROPIC_API_KEY only if set): no key configured, the package missing,
or any API error all fail SAFE - a None answer plus a plain-English
reason - never an exception the caller has to catch, and never a crash.

Every caller MUST run ai_gate.check() first (see that module's own
docstring - "never let an AI call run without the gate" is a
non-negotiable ground rule of the roadmap). This module does not know
about quotas, tiers or the spend cap at all; it only makes the call and
reports back the real token usage so the caller can log it via
ai_gate.record().
"""

import os

import ai_auth_state

# Haiku 4.5 - the model string already used elsewhere in this codebase
# for the one existing AI call (build_compounder_data.py's grammar
# check) - reused here rather than invented fresh, so there's exactly
# one spelling of the model name across the whole app. Every Phase 3-6
# and Phase 9-10 AI feature uses this model per the owner's locked-in
# decision (Sonnet 5 is reserved for Phase 7's research-note drafting
# and Phase 8's weekly brief only).
MODEL_HAIKU = "claude-haiku-4-5"

# Sonnet 5 - reserved for the two roadmap features that need a longer,
# more capable first draft rather than a short grounded answer: Phase 7's
# admin research-note drafting and Phase 8's personalised weekly brief.
# Never used for anything visitor-facing/high-volume (those stay on
# Haiku) - both its call sites are low-frequency (an admin drafting one
# note at a time; one brief per user per week), which is what keeps the
# higher per-call cost below immaterial even without prompt caching.
MODEL_SONNET = "claude-sonnet-5"

# Anthropic's published per-million-token API pricing for these models
# (anthropic.com/claude, checked 2026-08) - used to estimate each call's
# cost_usd for the spend cap/meter. Hardcoded constants rather than a
# live lookup: list pricing changes rarely enough that an occasionally-
# rechecked constant is simpler and more reliable than an extra network
# call (with its own failure modes) on every single question asked.
HAIKU_INPUT_USD_PER_MTOK = 1.00
HAIKU_OUTPUT_USD_PER_MTOK = 5.00
SONNET_INPUT_USD_PER_MTOK = 2.00
SONNET_OUTPUT_USD_PER_MTOK = 10.00

# TASK 105 (Commodities, 18 Dec 2026): the first-ever Batch API caller
# in this codebase (see commodities_engine.py). The Batch API prices
# every model at half its normal per-token rate - a genuinely
# different pricing tier from MODEL_SONNET above, not an alias for
# it, so it gets its own model string and its own pricing constants
# rather than reusing SONNET_*_USD_PER_MTOK. Half of Sonnet's own
# $2.00 input / $10.00 output per million tokens.
COMMODITIES_MODEL = "claude-sonnet-5-5"
COMMODITIES_INPUT_USD_PER_MTOK = SONNET_INPUT_USD_PER_MTOK / 2
COMMODITIES_OUTPUT_USD_PER_MTOK = SONNET_OUTPUT_USD_PER_MTOK / 2

# TASK 107 (Industries, 19 Dec 2026): a separately-named model constant
# for the Industries AI explanation pipeline (section 5's own "Sonnet
# 5.5 via Batch API ... one constant INDUSTRIES_MODEL" instruction) -
# the SAME literal model string as COMMODITIES_MODEL (same model, same
# batch-priced half of $2/$10 per million tokens), so estimate_cost_
# usd()'s own COMMODITIES_MODEL branch below already covers it BY
# VALUE - no extra branch needed. Named separately only so ai_usage_
# store's per-feature cost tracking ("commodities" vs "industries")
# and any future divergence between the two stay independent.
INDUSTRIES_MODEL = "claude-sonnet-5-5"

# TASK 116 (Cyclical gems, Director-directed, 26 Dec 2026): the first
# Opus-tier caller in this codebase - the Director's own spec names
# "Opus" explicitly for Step 3's deeper, cross-checked verdict (cyclical
# vs structural), unlike every other AI pipeline here, which uses the
# Sonnet branch. No existing Opus model string/pricing constant exists
# anywhere in this codebase to reuse, so both are added fresh here,
# following this file's own existing naming/pricing-constant convention
# (MODEL_SONNET + SONNET_*_USD_PER_MTOK, then COMMODITIES_MODEL as its
# own half-price Batch API tier). DRAFT pricing (flagged for Director
# review, same as every other draft number in this codebase): this
# sandboxed dev environment has no way to verify Anthropic's real
# published Opus per-token rate, so MODEL_OPUS's full-price constants
# are extrapolated from this file's own existing Sonnet numbers at
# a conservative ~7.5x input/output multiple (a realistic Opus-vs-
# Sonnet ratio based on this provider's typical model-tier pricing
# spread) rather than invented from nothing - MUST be checked against
# Anthropic's real published rate before CYCLICAL_GEMS_AI_LIVE is ever
# switched on for real.
MODEL_OPUS = "claude-opus-5"
OPUS_INPUT_USD_PER_MTOK = 15.00
OPUS_OUTPUT_USD_PER_MTOK = 75.00

# Cyclical gems' own Step 3 AI pipeline (temp_setback_ai_engine.py-style
# overnight Batches API submission) - half of MODEL_OPUS's full price,
# same "Batch API = half price" rule COMMODITIES_MODEL/INDUSTRIES_MODEL
# already follow for the Sonnet branch.
CYCLICAL_GEMS_MODEL = "claude-opus-5-5"
CYCLICAL_GEMS_INPUT_USD_PER_MTOK = OPUS_INPUT_USD_PER_MTOK / 2
CYCLICAL_GEMS_OUTPUT_USD_PER_MTOK = OPUS_OUTPUT_USD_PER_MTOK / 2

# The one required label (master AI-readiness instruction: "every
# AI-written block visibly labelled") every AI-written block on the
# site shows itself under - defined once here so its wording can never
# drift between Deep Dive's Ask box, My Portfolio's Ask tab, and every
# later phase that shows model output to a visitor.
ANSWER_LABEL = "AI-written summary of the site's data - not advice"


def _api_key():
    return (os.environ.get("ANTHROPIC_API_KEY") or "").strip() or None


def available():
    """True if an API key is configured AND the anthropic package
    imports. Callers use this to decide whether to show an Ask box at
    all, rather than showing one that can only ever fail."""
    if not _api_key():
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


def estimate_cost_usd(model, input_tokens, output_tokens, batch=False):
    """`batch=True` applies the Batches API's own 50% discount - ONLY
    correct to pass when the call actually went through client.
    messages.batches.create()/results(), never a synchronous ask()
    call (see commodities_engine.py's own two call paths: the real
    weekly job batches every commodity in one Batches API submission,
    batch=True; the admin test's on-demand button uses the plain
    synchronous endpoint for an immediate result, batch=False, at
    COMMODITIES_MODEL's own FULL price - which TASK 105's own spec
    defines as identical to MODEL_SONNET's $2.00/$10.00, the batch
    price being exactly half of that same number). TASK 105E
    (Director-directed, 24 Dec 2026, GLOBAL RULE): the real scheduled
    job now runs monthly, not weekly - still one Batches API
    submission per cycle covering every commodity."""
    if model == MODEL_HAIKU:
        return ((input_tokens or 0) / 1_000_000) * HAIKU_INPUT_USD_PER_MTOK + \
               ((output_tokens or 0) / 1_000_000) * HAIKU_OUTPUT_USD_PER_MTOK
    if model == MODEL_SONNET:
        return ((input_tokens or 0) / 1_000_000) * SONNET_INPUT_USD_PER_MTOK + \
               ((output_tokens or 0) / 1_000_000) * SONNET_OUTPUT_USD_PER_MTOK
    if model == COMMODITIES_MODEL:
        in_rate = COMMODITIES_INPUT_USD_PER_MTOK if batch else SONNET_INPUT_USD_PER_MTOK
        out_rate = COMMODITIES_OUTPUT_USD_PER_MTOK if batch else SONNET_OUTPUT_USD_PER_MTOK
        return ((input_tokens or 0) / 1_000_000) * in_rate + \
               ((output_tokens or 0) / 1_000_000) * out_rate
    if model == CYCLICAL_GEMS_MODEL:
        # TASK 116: same "batch=True applies the 50% Batches API
        # discount" rule as COMMODITIES_MODEL above - full price is
        # MODEL_OPUS's own rate, batch price is CYCLICAL_GEMS_MODEL's
        # own (exactly half of it).
        in_rate = CYCLICAL_GEMS_INPUT_USD_PER_MTOK if batch else OPUS_INPUT_USD_PER_MTOK
        out_rate = CYCLICAL_GEMS_OUTPUT_USD_PER_MTOK if batch else OPUS_OUTPUT_USD_PER_MTOK
        return ((input_tokens or 0) / 1_000_000) * in_rate + \
               ((output_tokens or 0) / 1_000_000) * out_rate
    return 0.0


def ask(system_prompt, user_message, model=MODEL_HAIKU, max_tokens=700, feature="ask", log=print,
        output_schema=None):
    """Runs one Anthropic call. Returns a dict, always with every key
    below - never raises:

        ok            bool - True only if a non-empty answer came back
        text          the answer, or None if ok is False
        error         a short, user-facing reason, or None if ok is True
        input_tokens / output_tokens - real counts from the API response
                      (0 if the call never reached Anthropic)
        cost_usd      estimate_cost_usd() of the above - 0.0 if ok is False
        model         echoed back, for the caller's logging convenience
        stop_reason   TASK 105B (Director-directed, urgent): the raw
                      Anthropic stop_reason ("end_turn", "max_tokens",
                      etc.), or None if the call never reached
                      Anthropic - lets a caller tell a genuinely cut-
                      off response (max_tokens too low) apart from an
                      ordinary malformed answer when logging a failure

    feature: TASK 80 (Director-directed, owner-approved, 27 Nov 2026) -
        a short label for ai_auth_state.record_failure()'s own
        "[ai_auth] FAILED <feature> <status>" log line when this call
        hits a 401/403 (e.g. portfolio_watchdog_engine.py passes
        "ai_watchdog") - every caller of this one shared function is
        covered without touching any of them individually; a success
        here also clears the Admin panel's "AI scoring failing"
        banner, same as a nightly top100 call succeeding would.
    log: where ai_auth_state's own log lines go - defaults to print,
        same as every other caller of ai_auth_state in this codebase.
    output_schema: TASK 119 (Director-directed, urgent, 26 Dec 2026) -
        optional JSON schema dict. When given, passed to Anthropic as
        `output_config={"format": {"type": "json_schema", "schema":
        output_schema}}` - the EXACT same structured-output shape
        every Batches API pipeline on this site already sends with its
        own request (see e.g. commodities_engine.py's own _batch_
        request_params()). Omitted (every caller that predates this
        parameter), behavior is byte-identical to before - the model
        is free to answer in prose, same as always. A caller that
        parses `result["text"]` as JSON should ALWAYS pass its own
        schema here - every admin/as-of synchronous ask() call on this
        site does, after this same task's own fix (a structured-output
        response still comes back as an ordinary text content block -
        resp.content's own block.type is still "text" - so no parsing
        change was needed here, only the request itself)."""
    result = {"ok": False, "text": None, "error": None,
              "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0,
              "model": model, "stop_reason": None}

    api_key = _api_key()
    if not api_key:
        result["error"] = "AI features aren't configured right now."
        return result
    try:
        import anthropic
    except ImportError:
        result["error"] = "AI features aren't available right now."
        return result

    try:
        client = anthropic.Anthropic(api_key=api_key)
        create_kwargs = dict(
            model=model,
            max_tokens=max_tokens,
            system=system_prompt,
            messages=[{"role": "user", "content": user_message}],
        )
        if output_schema is not None:
            create_kwargs["output_config"] = {"format": {"type": "json_schema", "schema": output_schema}}
        resp = client.messages.create(**create_kwargs)
        ai_auth_state.record_success(log=log)
        text = "".join(
            block.text for block in resp.content
            if getattr(block, "type", None) == "text"
        ).strip()
        input_tokens = getattr(resp.usage, "input_tokens", 0) or 0
        output_tokens = getattr(resp.usage, "output_tokens", 0) or 0
        result["input_tokens"] = input_tokens
        result["output_tokens"] = output_tokens
        result["cost_usd"] = estimate_cost_usd(model, input_tokens, output_tokens)
        result["stop_reason"] = getattr(resp, "stop_reason", None)
        if text:
            result["ok"] = True
            result["text"] = text
        else:
            result["error"] = "The model returned an empty response - please try again."
        return result
    except Exception as exc:
        # TASK 80 (27 Nov 2026) - see ai_auth_state.py's own docstring.
        status = ai_auth_state.auth_error_status(exc)
        if status is not None:
            ai_auth_state.record_failure(feature, status, log=log)
        result["error"] = f"Couldn't get an answer right now ({exc}) - please try again."
        return result


# TASK 114 (Director-directed, urgent, 25 Dec 2026, item 1): shared
# Batches API result-error reporting for every *_ai_engine.py pipeline
# that doesn't already have its own copy (commodities_engine.py,
# industries_ai_engine.py, temp_setback_ai_engine.py) - top100_engine.py
# keeps its own already-working, already-tested private copy of this
# same logic untouched (its own _serialize_batch_result_error()/
# _batch_result_error_type()) rather than being refactored to call this
# one, per this repo's "prefer additive changes over editing working
# code" rule. One result.result.error is an ErrorResponse WRAPPER (its
# own .type is always the literal "error", with no top-level .message at
# all) whose INNER .error object carries the real Anthropic type/
# message - see top100_engine.py's own _serialize_batch_result_error()
# docstring for the full history of that specific bug (a first fix
# logged a blank "error: " by picking the wrong level).
_BATCH_ERROR_LOG_CHAR_LIMIT = 500


def serialize_batch_result_error(result_error):
    """Full serialized payload for one non-succeeded batch result's
    result.result.error, truncated to _BATCH_ERROR_LOG_CHAR_LIMIT chars.
    model_dump_json() first (pydantic's own serialization, matches the
    SDK's real wire shape byte for byte), falling back to json.dumps(...,
    default=str) for anything that isn't a pydantic model. Never raises -
    a serialization failure itself becomes the logged string, never a
    lost result."""
    if result_error is None:
        return "null"
    try:
        return result_error.model_dump_json()[:_BATCH_ERROR_LOG_CHAR_LIMIT]
    except Exception:
        pass
    try:
        import json
        return json.dumps(result_error, default=str)[:_BATCH_ERROR_LOG_CHAR_LIMIT]
    except Exception:
        pass
    try:
        return repr(result_error)[:_BATCH_ERROR_LOG_CHAR_LIMIT]
    except Exception:
        return "<unserializable batch result error>"


def batch_result_error_type(result_error):
    """Best-effort error TYPE for a compact per-result log line (the
    full detail is serialize_batch_result_error() above) -
    result_error's own INNER .error.type when present (the real
    Anthropic error type, e.g. "invalid_request_error",
    "overloaded_error"), falling back to the outer wrapper's own .type
    ("error", literal - see serialize_batch_result_error()'s own
    docstring) only when the inner object is missing entirely."""
    if result_error is None:
        return "unknown"
    inner = getattr(result_error, "error", None)
    inner_type = getattr(inner, "type", None) if inner is not None else None
    return inner_type or getattr(result_error, "type", "unknown")
