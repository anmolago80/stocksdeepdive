"""
portfolio_watchdog_engine.py

AI-readiness roadmap Phase 5 (AI_ROADMAP_stocksdeepdive.md): the nightly
Portfolio AI watchdog. For every portfolio a user has opted into it (My
Portfolio -> Holdings -> Portfolio settings -> "AI watchdog"), re-scores
each holding the same way app.py's _analyze_holding() does (same
portfolio_health_engine / portfolio_news_engine calls, same composition -
this module can't import app.py itself, since app.py runs Streamlit
commands at module import time and is not a plain-importable module
outside a live Streamlit session), and - ONLY when something MATERIAL
changed since the last time this holding was checked - drafts a short,
factual "what changed" brief with Claude Haiku 4.5 and a one-line
thesis-check against the holding's own saved thesis text, then delivers
it by email and push. "Material" means portfolio_news_engine's own
materiality flag, the Health score moving past HEALTH_DELTA_THRESHOLD, or
the holding flipping to thesis-breaking - never just "a night went by."

Runs from scheduler_engine.py's nightly loop, NOT a live browser session,
so every per-user AI call goes through ai_gate.check()/record() exactly
as the Deep Dive and My Portfolio Ask boxes already do (ai_gate.py is
plain Python with no Streamlit dependency for precisely this reason - see
its own docstring, which already names this module by intent). A user's
quota is the SAME shared pool their live Ask-box use draws from - the
watchdog is one more caller of that one gate, not a separate budget, per
Phase 3's own design decision to keep exactly one pool across every AI
feature. Practically: a night with many material holdings could use up a
chunk of a Free user's daily 20-question quota before they wake up -
MAX_BRIEFS_PER_USER_PER_NIGHT bounds how much of one night's run any
single user can spend, but the shared-pool trade-off itself is a known,
deliberate consequence of that earlier design choice, not an oversight.

DEDUPLICATION: a small state table here (portfolio_watchdog_state) keeps
one signature string per (email, portfolio, ticker), built from the
current Health score, News risk score and the sorted set of "today"
news headlines - so the exact same unchanged material condition never
re-fires every night for the 3-day window portfolio_news_engine's own
"today" list naturally spans. A new signature always means at least one
of those numbers actually moved; an unchanged one is silently skipped,
no AI call made, no notification sent.

Every AI-written paragraph in the resulting email/push is labelled with
ai_client.ANSWER_LABEL, per the roadmap's own non-negotiable rule that
every AI-written block be visibly labelled.
"""

import json
import os
import sqlite3
from datetime import datetime, timezone

import requests

import ai_client
import ai_gate
import ai_usage_store
import email_auth
import i18n
import portfolio_health_engine
import portfolio_news_engine
import portfolio_store
import push_send
import results_store

# A Health-score move (either direction) at least this large counts as
# material on its own, independent of portfolio_news_engine's own
# materiality flag and the thesis-breaking flag - so a holding can trigger
# a brief purely on a quality/valuation-driven Health swing with no fresh
# news attached at all.
HEALTH_DELTA_THRESHOLD = 6.0

# A fast circuit breaker independent of ai_gate's own daily/monthly quota:
# never let one user's portfolio spend more than this many AI calls in one
# night, however many holdings changed - so a user with 40 holdings that
# all moved on the same news day doesn't burn their whole day's quota (or
# contribute unboundedly to the site-wide spend cap) in a single run.
MAX_BRIEFS_PER_USER_PER_NIGHT = 8

AI_FEATURE = "portfolio_watchdog"

# TASK 121E (Director-directed, owner-approved, 30 Dec 2026) - results-
# day thesis check: a SEPARATE AI feature name (own ai_usage_store
# line, own cap) from the routine nightly brief above - this one is
# triggered by a COMPANY EVENT (a fresh results_events row), not a
# per-holding material-change signature, and uses the STRONGER Opus
# model (same one top100_engine.MODEL_TOP100 uses for its own AI
# scoring) rather than Haiku, since a results-day thesis read is a
# one-off, higher-stakes judgment, not a routine nightly summary.
WATCHDOG_RESULTS_AI_FEATURE = "portfolio_watchdog_results"
WATCHDOG_RESULTS_MODEL = "claude-opus-5-5"

# A SITE-WIDE hard cap, same two-layer cost-governance shape temp_
# setback_v2_ai_engine.py/cyclical_gems_ai_engine.py already use
# (their own per-feature monthly cap, independent of ai_gate's own
# per-user quota) - checked via ai_usage_store's own existing per-
# feature monthly spend read, so this needs no new cost-tracking
# table of its own.
WATCHDOG_RESULTS_MONTHLY_CAP_USD = 2.0

# A results_events row younger than this many days is still "fresh
# enough" to trigger a thesis check - matches results_store.recent_
# event_for_ticker()'s own default window philosophy (results land a
# day or two after the actual report; this module's own nightly run
# needs to catch it within a few more).
RESULTS_EVENT_FRESH_WITHIN_DAYS = 5


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


DB_PATH = os.path.join(_data_dir(), "stocksdeepdive.db")


def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS portfolio_watchdog_state (
            email TEXT NOT NULL,
            portfolio TEXT NOT NULL,
            ticker TEXT NOT NULL,
            signature TEXT NOT NULL,
            last_notified_at TEXT NOT NULL,
            PRIMARY KEY (email, portfolio, ticker)
        )"""
    )
    # TASK 121E (Director-directed, owner-approved, 30 Dec 2026) - one
    # row per (ticker, report_date) results-day thesis check this
    # module has already run - own table, never touching results_
    # events' own "notified" flag (owned by results_engine.py's own,
    # unrelated "a ticker you watch just reported" notification).
    conn.execute(
        """CREATE TABLE IF NOT EXISTS portfolio_watchdog_thesis_check (
            ticker TEXT NOT NULL,
            report_date TEXT NOT NULL,
            checked_at TEXT NOT NULL,
            any_challenged INTEGER NOT NULL,
            PRIMARY KEY (ticker, report_date)
        )"""
    )
    return conn


def _thesis_check_done(ticker, report_date):
    with _conn() as conn:
        row = conn.execute(
            "SELECT any_challenged FROM portfolio_watchdog_thesis_check "
            "WHERE ticker = ? AND report_date = ?",
            (ticker, report_date),
        ).fetchone()
    return (True, bool(row[0])) if row else (False, False)


def _record_thesis_check(ticker, report_date, any_challenged):
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO portfolio_watchdog_thesis_check "
            "(ticker, report_date, checked_at, any_challenged) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(ticker, report_date) DO UPDATE SET "
            "checked_at = excluded.checked_at, any_challenged = excluded.any_challenged",
            (ticker, report_date, now, int(bool(any_challenged))),
        )


def _get_last_signature(email, portfolio, ticker):
    with _conn() as conn:
        row = conn.execute(
            "SELECT signature FROM portfolio_watchdog_state "
            "WHERE email = ? AND portfolio = ? AND ticker = ?",
            (email, portfolio, ticker),
        ).fetchone()
    return row[0] if row else None


def _record_signature(email, portfolio, ticker, signature):
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO portfolio_watchdog_state "
            "(email, portfolio, ticker, signature, last_notified_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(email, portfolio, ticker) DO UPDATE SET "
            "signature = excluded.signature, last_notified_at = excluded.last_notified_at",
            (email, portfolio, ticker, signature, now),
        )


def get_last_notified(email, portfolio, ticker):
    """ISO timestamp of the last brief actually sent for this holding, or
    None - read-only, used by app.py to show a "last watchdog brief"
    caption next to the thesis editor. Never writes."""
    if not email or not portfolio or not ticker:
        return None
    with _conn() as conn:
        row = conn.execute(
            "SELECT last_notified_at FROM portfolio_watchdog_state "
            "WHERE email = ? AND portfolio = ? AND ticker = ?",
            (email, portfolio, ticker.upper()),
        ).fetchone()
    return row[0] if row else None


# -----------------------------------
# Mailgun send - identical config/call shape to digest_engine.py and
# announce_engine.py (same Mailgun account, own "from" address).
# -----------------------------------

def _cfg():
    domain = os.environ.get("MAILGUN_DOMAIN", "").strip()
    return {
        "api_key": os.environ.get("MAILGUN_API_KEY", "").strip(),
        "domain": domain,
        "from": os.environ.get("MAILGUN_FROM", "").strip()
                or (f"StocksDeepDive <watchdog@{domain}>" if domain else ""),
        "base_url": (
            os.environ.get("MAILGUN_BASE_URL", "").strip()
            or os.environ.get("MAILGUN_API_BASE_URL", "").strip().removesuffix("/v3")
            or "https://api.mailgun.net"
        ).rstrip("/"),
        "site": os.environ.get("SITE_BASE_URL", "").strip()
                or "https://stocksdeepdive.com",
    }


def is_configured():
    c = _cfg()
    return bool(c["api_key"] and c["domain"])


def _send(to_email, subject, html_body):
    c = _cfg()
    resp = requests.post(
        f"{c['base_url']}/v3/{c['domain']}/messages",
        auth=("api", c["api_key"]),
        data={"from": c["from"], "to": [to_email],
              "subject": subject, "html": html_body},
        timeout=20,
    )
    resp.raise_for_status()
    return True


def _brief_html(ticker, link, ai_text, lang="en"):
    return f"""
<tr><td style="padding:14px 28px 4px 28px;font-family:Arial,Helvetica,sans-serif;">
  <div style="font-size:15px;font-weight:bold;color:#0f172a;">
    <a href="{link}" style="color:#0f766e;text-decoration:none;">{ticker}</a>
  </div>
  <div style="font-size:13.5px;color:#334155;line-height:1.6;padding-top:6px;white-space:pre-wrap;">{ai_text}</div>
  <div style="font-size:11px;color:#94a3b8;padding-top:6px;">{i18n.t("email.ai_label", lang)}</div>
</td></tr>
"""


def _email_html(briefs, site, lang="en"):
    """lang (Español completion, Part 2): heading/intro/footer/AI-label
    chrome. Each brief's own AI-written text is requested directly in
    Spanish from the model when lang=="es" (see _SYSTEM_PROMPT/
    _build_prompt below) rather than translated after the fact."""
    body_rows = "".join(
        _brief_html(b["ticker"], f"{site}/deep-dive?ticker={b['ticker']}", b["text"], lang=lang)
        for b in briefs
    )
    date_label = i18n.format_date_dmy(datetime.now(timezone.utc), lang)
    n = len(briefs)
    heading = i18n.t(
        "email.watchdog.heading_one" if n == 1 else "email.watchdog.heading_many", lang, n=n,
    )
    return f"""\
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#f4f7fa;">
<tr><td align="center" style="padding:24px 12px;">
  <table role="presentation" width="620" cellpadding="0" cellspacing="0" border="0" style="background-color:#ffffff;border:1px solid #e2e8f0;">
    <tr><td style="padding:24px 28px 6px 28px;font-family:Arial,Helvetica,sans-serif;">
      <span style="font-size:22px;font-weight:bold;color:#0f172a;">Stocks</span><span style="font-size:22px;font-weight:bold;color:#0d9488;">DeepDive</span>
      <div style="font-size:15px;color:#334155;padding-top:6px;font-weight:bold;">{heading}</div>
      <div style="font-size:13px;color:#64748b;padding-top:4px;">{i18n.t("email.watchdog.intro", lang, date=date_label)}</div>
    </td></tr>
    {body_rows}
    <tr><td style="padding:16px 28px 24px 28px;font-family:Arial,Helvetica,sans-serif;font-size:11px;color:#94a3b8;line-height:1.6;">
      {i18n.t("email.watchdog.footer", lang)}
    </td></tr>
  </table>
</td></tr>
</table>
"""


# -----------------------------------
# Per-holding analysis - mirrors app.py's _analyze_holding() composition.
# That function itself has no Streamlit dependency, but app.py as a whole
# cannot be imported outside a live Streamlit run (st.set_page_config() at
# module level), so the same few engine calls are repeated here rather
# than imported. Deliberately omits _dcf_overrides_for()/manual IV
# override lookups app.py's live page also threads through - an
# admin/user DCF override changes what the interactive page displays, not
# the nightly factual signal this job cares about (Health score direction,
# materiality, thesis fit).
# -----------------------------------

def _analyze_holding(h):
    is_etf = (h.get("kind") or "STOCK").upper() == "ETF"
    snap = portfolio_health_engine.fetch_snapshot(h["ticker"])
    # PART B STEP B3 (Director, 6 Oct 2026, instruction_portfolio_
    # scoring_and_currency_table.md): same single dispatch point as
    # app.py's own _analyze_holding() - with the switch unset, this is
    # byte-identical to before this commit.
    v2_live = portfolio_news_engine.is_health_news_v2_live()
    try:
        if v2_live:
            news = portfolio_news_engine.analyze_holding_news_v2(
                h["ticker"], name=h.get("name"), thesis_drivers=h.get("thesis_drivers"),
                buy_date=h.get("buy_date"), is_etf=is_etf,
            )
        else:
            news = portfolio_news_engine.analyze_holding_news(
                h["ticker"], name=h.get("name"), thesis_drivers=h.get("thesis_drivers"),
                buy_date=h.get("buy_date"), is_etf=is_etf,
            )
    except Exception:
        news = None
    if v2_live:
        components = portfolio_health_engine.compute_health_components_v2(
            snap, h.get("kind"), baseline=h.get("baseline"), buy_date=h.get("buy_date"), news=news,
        )
    else:
        components = portfolio_health_engine.compute_health_components(
            snap, h.get("kind"), baseline=h.get("baseline"), buy_date=h.get("buy_date"), news=news,
        )
    # PART C STEP C2 (Director, 6 Oct 2026): same dispatch point as
    # app.py's own _analyze_holding(), for PROGRESS_V2_LIVE.
    if portfolio_health_engine.is_progress_v2_live():
        progress = portfolio_health_engine.compute_progress_v2(
            snap, h.get("baseline"), h.get("kind"), h.get("buy_price"), buy_date=h.get("buy_date"),
        )
    else:
        progress = portfolio_health_engine.compute_progress(
            snap, h.get("baseline"), h.get("kind"), h.get("buy_price"), buy_date=h.get("buy_date"),
        )
    if v2_live:
        health = portfolio_health_engine.compute_health_v2(
            components, news=news, is_etf=is_etf, progress_overall=progress.get("overall"),
        )
    else:
        health = portfolio_health_engine.compute_health(
            components, news=news, is_etf=is_etf, progress_overall=progress.get("overall"),
        )
    # TASK 17 (Director-directed, 23 Oct 2026): the SAME HEALTH_
    # EVOLUTION_LIVE dispatch point as app.py's own _analyze_holding() -
    # the nightly watchdog's email/push digest must never show a
    # different action than the live Portfolio page. With the switch
    # unset (default), this is a no-op.
    _valuation_mos = (components.get("Valuation") or {}).get("current")
    health = portfolio_health_engine.apply_live_evolution_switch(
        health, snap, h.get("baseline"), h.get("kind"), h.get("buy_price"), h.get("buy_date"),
        ticker=h["ticker"], valuation_mos_pct=_valuation_mos,
    )
    return {"snapshot": snap, "news": news, "health": health, "is_etf": is_etf,
            "method": ("v2" if v2_live else "v1")}


def _signature(health, news):
    overall = health.get("overall")
    risk = (news or {}).get("news_risk_score")
    today_keys = sorted(
        f"{(e.get('date').isoformat() if e.get('date') else 'undated')}::{e.get('title', '')}"
        for e in ((news or {}).get("today") or [])
    )
    return f"{overall}|{risk}|{'|'.join(today_keys)}"


def _is_material(health, news, prev_overall):
    if news and news.get("material"):
        return True
    if health.get("thesis_breaking"):
        return True
    if prev_overall is not None and health.get("overall") is not None:
        if abs(health["overall"] - prev_overall) >= HEALTH_DELTA_THRESHOLD:
            return True
    return False


_SYSTEM_PROMPT = (
    "You write short, factual 'what changed' briefs for one stock a "
    "reader already owns, using ONLY the data given to you below - never "
    "invented numbers, never a buy/hold/sell recommendation, never advice "
    "of any kind. State plainly what moved (health score, news, price) "
    "and, if the reader's own saved thesis is given, add one sentence "
    "noting whether anything below appears to support or challenge that "
    "thesis - as a factual observation, not a verdict. 3-5 sentences, "
    "plain language, no bullet points, no headers."
)

# Español completion, Part 2: appended to _SYSTEM_PROMPT (same one AI
# call, same ai_gate cost) when the recipient's sign-up language is "es" -
# same "instruct the model to write in Spanish" approach the instruction
# asks for on the weekly brief, applied here too so this email's AI
# paragraph isn't the one English block on an otherwise-Spanish page.
_SYSTEM_PROMPT_ES_SUFFIX = (
    " Write your entire response in natural, fluent Spanish (the reader "
    "is a Spanish speaker) - still 3-5 sentences, plain language, no "
    "bullet points, no headers."
)


def _build_prompt(ticker, h, analysis, prev_overall):
    health = analysis["health"]
    news = analysis["news"] or {}
    lines = [f"Ticker: {ticker}"]
    if h.get("thesis"):
        lines.append(f"Investor's saved thesis: {h['thesis']}")
    # TASK 17 (Director-directed, 23 Oct 2026): with HEALTH_EVOLUTION_
    # LIVE on, health["overall"] can legitimately be None ("not enough
    # data yet" - e.g. no new annual report since purchase) - the old
    # bare f-string would have printed the literal text "None/100".
    _label = health.get("score_label") or "Health score"
    _overall = health.get("overall")
    overall_line = (f"{_label} now: {_overall}/100" if _overall is not None
                     else f"{_label}: Not enough data yet")
    if prev_overall is not None and _overall is not None:
        overall_line += f" (was {prev_overall}/100 at last check)"
    lines.append(overall_line)
    if health.get("action"):
        lines.append(f"Health verdict: {health['action']}")
    _bqt = health.get("business_quality_today")
    if _bqt is not None:
        lines.append(
            "Business quality today (information only, no action attached): "
            + (f"{_bqt.get('overall')}/100" if _bqt.get("overall") is not None else "n/a")
        )
    if health.get("review_now"):
        lines.append("Flag: Review now - thesis-breaking news detected since purchase.")
    if health.get("thesis_breaking"):
        lines.append("Flag: thesis-threatening news detected.")
    if news.get("today"):
        lines.append("Recent relevant news:")
        for e in news["today"][:5]:
            d = e["date"].strftime("%Y-%m-%d") if e.get("date") else "undated"
            lines.append(f"- [{d}] {e.get('title')} (severity: {e.get('severity')})")
    return "\n".join(lines)


# -----------------------------------
# TASK 121E (Director-directed, owner-approved, 30 Dec 2026) - results-
# day thesis check: on a ticker's own results day, compares each of
# its "Company Potential" thesis points (the owner's own hand-written
# research, never a user-typed field) against the fresh before/after
# results data with Opus, and flags any point the results genuinely
# challenge.
# -----------------------------------

def _company_potential_thesis_points(ticker):
    """[{"group", "label", "text"}, ...] - every non-empty text-group
    item on file for `ticker` in the Company Potential research data
    (compounder_data.json), read DIRECTLY (this module can't import
    app.py - see this module's own docstring) via build_compounder_
    data's own data-dir/seed helpers, the SAME plain-JSON file app.py's
    _load_compounder_data() reads. [] (never raises) when the file is
    missing, unreadable, or this ticker has no Company Potential
    coverage at all - the caller falls back to the holding's own saved
    free-text thesis in that case (see thesis_points_for_holding())."""
    try:
        import build_compounder_data
        build_compounder_data._cp_seed_from_repo_if_missing("compounder_data.json")
        path = os.path.join(build_compounder_data._cp_data_dir(), "compounder_data.json")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            data = json.load(f)
        groups = (data.get("sections", {}).get("Company Potential", {})
                  .get("text_groups", {}).get(ticker.upper(), []))
        points = []
        for g in groups:
            for item in g.get("items", []):
                text = (item.get("text") or "").strip()
                if text:
                    points.append({"group": g.get("title"), "label": item.get("label"), "text": text})
        return points
    except Exception:
        return []


def thesis_points_for_holding(h):
    """The thesis points a results-day check compares against for one
    holding `h` (portfolio_store.get_holdings()' own row shape) -
    Company Potential's own research when it exists for this ticker
    (richer, multi-point, the owner's own written judgment), falling
    back to the holding's own single saved free-text "thesis" field
    (same field the routine nightly brief already uses) as ONE point
    when no Company Potential coverage exists yet - never an empty
    check just because a ticker hasn't been researched yet."""
    points = _company_potential_thesis_points(h["ticker"])
    if points:
        return points
    if (h.get("thesis") or "").strip():
        return [{"group": "Saved thesis", "label": "Thesis", "text": h["thesis"].strip()}]
    return []


def cost_this_month_usd():
    """This calendar month's real spend on WATCHDOG_RESULTS_AI_FEATURE
    alone (ai_usage_store's own existing per-feature breakdown - no
    new cost-tracking table needed)."""
    return ai_usage_store.usage_by_feature_this_month().get(
        WATCHDOG_RESULTS_AI_FEATURE, {}).get("cost_usd", 0.0)


_RESULTS_CHECK_SYSTEM_PROMPT = (
    "You are checking whether a company's own just-reported results still support "
    "specific, pre-existing investment thesis points an analyst wrote BEFORE those "
    "results. For EACH thesis point given, decide: \"confirmed\" (the results support "
    "or are consistent with this point), \"challenged\" (the results genuinely "
    "contradict or undermine this point), or \"unclear\" (the results say nothing "
    "either way, or there isn't enough information). Be conservative - only mark "
    "\"challenged\" when the results actually conflict with the point, never for "
    "ordinary short-term noise. Use ONLY the figures given below - never invent a "
    "number. Return JSON only: points (one entry per thesis point given, each with "
    "label, verdict, reason - one short factual sentence), overall_flag "
    "(\"review_needed\" if ANY point is challenged, else \"ok\")."
)

_RESULTS_CHECK_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "points": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": "string"},
                    "verdict": {"type": "string", "enum": ["confirmed", "challenged", "unclear"]},
                    "reason": {"type": "string"},
                },
                "required": ["label", "verdict", "reason"],
            },
        },
        "overall_flag": {"type": "string", "enum": ["ok", "review_needed"]},
    },
    "required": ["points", "overall_flag"],
}


def _build_results_check_prompt(ticker, points, event):
    lines = [f"Ticker: {ticker}", f"Results reported: {event.get('report_date')}", ""]
    what_moved = event.get("what_moved") or []
    if what_moved:
        lines.append("What moved since the last report:")
        for m in what_moved[:10]:
            lines.append(f"- {m}")
    before, after = event.get("before") or {}, event.get("after") or {}
    if before or after:
        lines.append("")
        lines.append(f"Health score before: {before.get('overall')}  ->  after: {after.get('overall')}")
    lines.append("")
    lines.append("Thesis points to check (each from the owner's own written research):")
    for i, p in enumerate(points, 1):
        lines.append(f"{i}. [{p.get('group')}] {p.get('label')}: {p.get('text')}")
    return "\n".join(lines)


def check_thesis_points_against_results(email, ticker, points, event, log=print):
    """ONE Opus call covering EVERY thesis point for `ticker` at once
    (never one call per point - this module's own nightly run could
    easily have several results-day tickers in one night, and an N-
    calls-per-ticker design would blow through WATCHDOG_RESULTS_
    MONTHLY_CAP_USD far faster for no real benefit over one combined,
    structured-output call). Gated by BOTH the site-wide monthly cap
    (checked first - cheapest, no per-user call needed) and the SAME
    ai_gate.check()/record() pool the routine nightly brief already
    draws from, per this module's own "shared pool, not a separate
    budget" design. Returns {"ok", "points": [{"label","verdict",
    "reason"}], "overall_flag", "cost_usd", "error"}."""
    if not points:
        return {"ok": False, "error": "no thesis points to check", "points": [], "overall_flag": None}
    if cost_this_month_usd() >= WATCHDOG_RESULTS_MONTHLY_CAP_USD:
        log(f"[watchdog] results-day thesis check for {ticker} skipped - "
            f"${WATCHDOG_RESULTS_MONTHLY_CAP_USD:.2f}/month cap reached")
        return {"ok": False, "error": "monthly cost cap reached", "points": [], "overall_flag": None}
    allowed, gate_msg, _tier = ai_gate.check(email, WATCHDOG_RESULTS_AI_FEATURE)
    if not allowed:
        return {"ok": False, "error": gate_msg, "points": [], "overall_flag": None}
    result = ai_client.ask(
        _RESULTS_CHECK_SYSTEM_PROMPT, _build_results_check_prompt(ticker, points, event),
        model=WATCHDOG_RESULTS_MODEL, max_tokens=1200, feature=WATCHDOG_RESULTS_AI_FEATURE, log=log,
        output_schema=_RESULTS_CHECK_RESPONSE_SCHEMA,
    )
    if result["input_tokens"] or result["output_tokens"]:
        try:
            ai_gate.record(email, WATCHDOG_RESULTS_AI_FEATURE, result["model"],
                            result["input_tokens"], result["output_tokens"], result["cost_usd"])
        except Exception:
            pass
    if not result["ok"]:
        return {"ok": False, "error": result["error"], "points": [], "overall_flag": None,
                "cost_usd": result["cost_usd"]}
    try:
        parsed = json.loads(result["text"])
    except Exception as e:
        return {"ok": False, "error": f"invalid JSON: {e}", "points": [], "overall_flag": None,
                "cost_usd": result["cost_usd"]}
    return {"ok": True, "points": parsed.get("points") or [], "overall_flag": parsed.get("overall_flag"),
            "cost_usd": result["cost_usd"], "error": None}


def run_results_day_thesis_checks(log=print):
    """TASK 121E's own nightly entry point - for every ticker held in
    AT LEAST ONE AI-watchdog-opted-in portfolio with a fresh (within
    RESULTS_EVENT_FRESH_WITHIN_DAYS days), not-yet-thesis-checked
    results event, runs ONE check_thesis_points_against_results() call
    and, if ANY point came back "challenged", sends a bell/push alert
    (push_send - the SAME delivery channel the routine brief already
    uses) to every opted-in holder of that ticker, distinct from and
    IN ADDITION TO the routine nightly brief (a results-day thesis
    challenge is its own, more urgent signal, not folded into the
    ordinary "what changed" email). Returns {"checked", "challenged",
    "skipped_no_points", "skipped_cap_or_gate", "errors"}."""
    summary = {"checked": 0, "challenged": 0, "skipped_no_points": 0,
               "skipped_cap_or_gate": 0, "errors": 0}
    if not ai_client.available():
        return summary
    owners = portfolio_store.list_portfolio_owners()
    if not owners:
        return summary

    # ticker -> [(email, portfolio), ...] - every opted-in holder, so
    # one results event is checked ONCE per ticker (never once per
    # holder) but still notifies every holder who owns it.
    holders_by_ticker = {}
    for email, portfolio in owners:
        for h in portfolio_store.get_holdings(email, portfolio):
            holders_by_ticker.setdefault(h["ticker"].upper(), []).append((email, portfolio, h))

    site = _cfg()["site"]
    push_configured = push_send.is_configured()

    for ticker, holder_rows in holders_by_ticker.items():
        try:
            event = results_store.recent_event_for_ticker(ticker, within_days=RESULTS_EVENT_FRESH_WITHIN_DAYS)
            if not event:
                continue
            already_done, _ = _thesis_check_done(ticker, event["report_date"])
            if already_done:
                continue
            _, _, h = holder_rows[0]
            points = thesis_points_for_holding(h)
            if not points:
                summary["skipped_no_points"] += 1
                _record_thesis_check(ticker, event["report_date"], False)
                continue
            # Billed to the FIRST holder's own ai_gate quota - the one
            # call's own cost already counts fully against the site-
            # wide WATCHDOG_RESULTS_MONTHLY_CAP_USD regardless of which
            # user's own pool records it; this is a company-level
            # check shared across every holder, not a per-user spend.
            first_email = holder_rows[0][0]
            check = check_thesis_points_against_results(first_email, ticker, points, event, log=log)
            if not check["ok"]:
                summary["skipped_cap_or_gate"] += 1
                log(f"[watchdog] results-day thesis check for {ticker} skipped: {check['error']}")
                continue
            summary["checked"] += 1
            any_challenged = check["overall_flag"] == "review_needed"
            _record_thesis_check(ticker, event["report_date"], any_challenged)
            if not any_challenged:
                continue
            summary["challenged"] += 1
            if push_configured:
                for email, portfolio, _h in holder_rows:
                    try:
                        _lang = email_auth.get_signup_lang(email)
                        push_send.send_to_email(
                            email,
                            i18n.t("push.watchdog_thesis.title", _lang, ticker=ticker),
                            i18n.t("push.watchdog_thesis.body", _lang, ticker=ticker),
                            url=f"{site}/deep-dive?ticker={ticker}",
                        )
                    except Exception as e:
                        log(f"[watchdog] thesis-challenge push to "
                            f"{email_auth.log_safe_email(email)}: {e}")
        except Exception as e:
            summary["errors"] += 1
            log(f"[watchdog] results-day thesis check for {ticker} failed: {e}")

    return summary


def run_nightly_watchdog(log=print):
    """Send each opted-in user one combined email (+ best-effort push) for
    every holding with a material change since its last recorded
    signature. Returns {'users_notified', 'briefs_sent',
    'skipped_no_change', 'gate_blocked', 'errors', 'thesis_checks'} -
    TASK 121E (Director-directed, owner-approved, 30 Dec 2026):
    'thesis_checks' is run_results_day_thesis_checks()'s own summary,
    folded into this SAME nightly call (an upgrade to the existing
    watchdog, never a separate scheduler job/feature of its own - see
    that function's own docstring for what it does)."""
    summary = {"users_notified": 0, "briefs_sent": 0, "skipped_no_change": 0,
               "gate_blocked": 0, "errors": 0, "thesis_checks": {}}
    if not ai_client.available():
        log("[watchdog] AI features not configured (ANTHROPIC_API_KEY) - skipping")
        return summary

    try:
        summary["thesis_checks"] = run_results_day_thesis_checks(log=log)
    except Exception as e:
        log(f"[watchdog] results-day thesis checks failed: {e}")

    owners = portfolio_store.list_portfolio_owners()
    if not owners:
        log("[watchdog] no portfolios have the AI watchdog enabled - nothing to do")
        return summary

    site = _cfg()["site"]
    push_configured = push_send.is_configured()
    email_configured = is_configured()

    for email, portfolio in owners:
        # Audit fix B5 (Fable finding S6, 10 Oct 2026): every log line
        # below uses this short, non-reversible tag instead of the raw
        # address - see email_auth.log_safe_email()'s own docstring.
        _safe_email = email_auth.log_safe_email(email)
        try:
            # Español completion, Part 2: resolved once per user (a
            # first-touch-only column - see email_auth.get_signup_lang's
            # own docstring), reused for every holding's AI prompt and
            # for the combined email/push below.
            _lang = email_auth.get_signup_lang(email)
            holdings = portfolio_store.get_holdings(email, portfolio)
            briefs = []
            for h in holdings:
                if len(briefs) >= MAX_BRIEFS_PER_USER_PER_NIGHT:
                    log(f"[watchdog] {_safe_email}/{portfolio}: hit the "
                        f"{MAX_BRIEFS_PER_USER_PER_NIGHT}/night cap, stopping early")
                    break
                ticker = h["ticker"]
                try:
                    analysis = _analyze_holding(h)
                except Exception as e:
                    summary["errors"] += 1
                    # Audit fix B5: error line - portfolio name dropped,
                    # ticker kept (public market data, not personal).
                    log(f"[watchdog] {_safe_email}/{ticker}: analysis failed: {e}")
                    continue

                health, news = analysis["health"], analysis["news"]
                prev_overall = portfolio_health_engine.record_health_run(
                    email, portfolio, ticker, health.get("overall"),
                    news_risk=(news or {}).get("news_risk_score"), method=analysis.get("method"),
                )
                if not _is_material(health, news, prev_overall):
                    summary["skipped_no_change"] += 1
                    continue
                sig = _signature(health, news)
                if sig == _get_last_signature(email, portfolio, ticker):
                    summary["skipped_no_change"] += 1
                    continue

                allowed, gate_msg, _tier = ai_gate.check(email, AI_FEATURE)
                if not allowed:
                    summary["gate_blocked"] += 1
                    log(f"[watchdog] {_safe_email}/{portfolio}: AI gate blocked "
                        f"({gate_msg}) - stopping this user's run")
                    break

                _system_prompt = _SYSTEM_PROMPT + (_SYSTEM_PROMPT_ES_SUFFIX if _lang == "es" else "")
                result = ai_client.ask(_system_prompt,
                                       _build_prompt(ticker, h, analysis, prev_overall),
                                       feature="ai_watchdog", log=log)
                if result["input_tokens"] or result["output_tokens"]:
                    try:
                        ai_gate.record(email, AI_FEATURE, result["model"],
                                       result["input_tokens"], result["output_tokens"],
                                       result["cost_usd"])
                    except Exception:
                        pass
                if not result["ok"]:
                    summary["errors"] += 1
                    # Audit fix B5: error line - portfolio name dropped.
                    log(f"[watchdog] {_safe_email}/{ticker}: AI call failed: "
                        f"{result['error']}")
                    continue

                _record_signature(email, portfolio, ticker, sig)
                briefs.append({"ticker": ticker, "text": result["text"]})
                summary["briefs_sent"] += 1

            if not briefs:
                continue

            sent_anything = False
            _tickers_joined = ", ".join(b["ticker"] for b in briefs)
            if email_configured:
                try:
                    subject = i18n.t("email.watchdog.subject", _lang, tickers=_tickers_joined)
                    _send(email, subject, _email_html(briefs, site, lang=_lang))
                    sent_anything = True
                except Exception as e:
                    summary["errors"] += 1
                    log(f"[watchdog] email to {_safe_email}: {e}")
            # Best-effort push alongside the email above, same failure
            # isolation announce_engine.announce_rebuild uses: a bad/
            # expired push subscription must never affect whether the
            # email above sent, and vice versa.
            if push_configured:
                try:
                    title = i18n.t("push.watchdog.title", _lang, tickers=_tickers_joined)
                    push_send.send_to_email(
                        email, title, i18n.t("push.watchdog.body", _lang),
                        url=f"{site}/portfolio",
                    )
                    sent_anything = True
                except Exception as e:
                    log(f"[watchdog] push to {_safe_email}: {e}")
            if sent_anything:
                summary["users_notified"] += 1
                log(f"[watchdog] notified {_safe_email} ({len(briefs)} holdings)")
        except Exception as e:
            summary["errors"] += 1
            # Audit fix B5: error line - portfolio name dropped.
            log(f"[watchdog] {_safe_email}: {e}")

    return summary


if __name__ == "__main__":
    run_nightly_watchdog()
