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
import re
import sqlite3
from datetime import datetime, timezone

import requests

import ai_client
import ai_gate
import ai_usage_store
import email_auth
import i18n
import owner_alerts_store
import portfolio_health_engine
import portfolio_news_engine
import portfolio_store
import push_send
import results_store


def _truthy(v):
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


# TASK 133 PART B1 (Director-directed, owner-approved, 31 Dec 2026) -
# off (default): the results-day thesis check runs only for the
# OWNER's own holdings, and app.py's own "Thesis points" section on a
# holding is visible only to the owner. =1: everyone with the AI
# watchdog turned on. The existing nightly Haiku watchdog below
# (run_nightly_watchdog()) is UNCHANGED by this switch either way -
# see that function's own docstring.
WATCHDOG_THESIS_LIVE = _truthy(os.environ.get("WATCHDOG_THESIS_LIVE"))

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
    # TASK 121E/133 PART B5 (Director-directed, owner-approved, 30/31
    # Dec 2026) - one row per (ticker, report_date) results-day thesis
    # check this module has already run - own table, never touching
    # results_events' own "notified" flag (owned by results_engine.py's
    # own, unrelated "a ticker you watch just reported" notification).
    # points_json holds the FULL per-point {label, status, reason} list
    # so a holding's own "Thesis points" section can show the latest
    # result per point, not just a single aggregate flag.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS portfolio_watchdog_thesis_check (
            ticker TEXT NOT NULL,
            report_date TEXT NOT NULL,
            checked_at TEXT NOT NULL,
            points_json TEXT NOT NULL,
            any_broken INTEGER NOT NULL,
            any_weakening INTEGER NOT NULL,
            PRIMARY KEY (ticker, report_date)
        )"""
    )
    # TASK 133 PART B3 - a user's own edited thesis points for one
    # (email, portfolio, ticker) holding. Once saved, ALWAYS used in
    # place of the Company Potential research / saved free-text thesis
    # (see thesis_points_for_holding()) - a compounder_data.json
    # rebuild (a fresh Research upload) must never silently overwrite
    # a user's own edits. "Reset to research" (delete_thesis_edit())
    # discards this row, reverting to the research-driven points.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS portfolio_watchdog_thesis_edit (
            email TEXT NOT NULL,
            portfolio TEXT NOT NULL,
            ticker TEXT NOT NULL,
            points_json TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (email, portfolio, ticker)
        )"""
    )
    return conn


def _thesis_check_done(ticker, report_date):
    with _conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM portfolio_watchdog_thesis_check "
            "WHERE ticker = ? AND report_date = ?",
            (ticker, report_date),
        ).fetchone()
    return row is not None


def _record_thesis_check(ticker, report_date, points, any_broken, any_weakening):
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO portfolio_watchdog_thesis_check "
            "(ticker, report_date, checked_at, points_json, any_broken, any_weakening) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(ticker, report_date) DO UPDATE SET "
            "checked_at = excluded.checked_at, points_json = excluded.points_json, "
            "any_broken = excluded.any_broken, any_weakening = excluded.any_weakening",
            (ticker, report_date, now, json.dumps(points),
             int(bool(any_broken)), int(bool(any_weakening))),
        )


def latest_thesis_check(ticker):
    """TASK 133 PART B5 - the most recent stored results-day thesis
    check for `ticker` (whatever report_date it was for), or None -
    read-only, used by app.py's own "Thesis points" section to show
    the latest status per point + the date it was checked."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT report_date, checked_at, points_json, any_broken, any_weakening "
            "FROM portfolio_watchdog_thesis_check WHERE ticker = ? "
            "ORDER BY report_date DESC LIMIT 1",
            (ticker.upper(),),
        ).fetchone()
    if not row:
        return None
    return {"report_date": row[0], "checked_at": row[1], "points": json.loads(row[2]),
            "any_broken": bool(row[3]), "any_weakening": bool(row[4])}


def get_thesis_edit(email, portfolio, ticker):
    """TASK 133 PART B3 - [{"key","label","text"}, ...] the user has
    SAVED for this holding, or None if they've never edited it (in
    which case thesis_points_for_holding() falls through to the
    research-driven points)."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT points_json FROM portfolio_watchdog_thesis_edit "
            "WHERE email = ? AND portfolio = ? AND ticker = ?",
            (email, portfolio, ticker.upper()),
        ).fetchone()
    return json.loads(row[0]) if row else None


def save_thesis_edit(email, portfolio, ticker, points):
    """Persists the user's own edited thesis points for this holding.
    Once saved, ALWAYS used in place of the research-driven points
    (see thesis_points_for_holding()) - a compounder_data.json rebuild
    can never silently overwrite this row."""
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO portfolio_watchdog_thesis_edit "
            "(email, portfolio, ticker, points_json, updated_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(email, portfolio, ticker) DO UPDATE SET "
            "points_json = excluded.points_json, updated_at = excluded.updated_at",
            (email, portfolio, ticker.upper(), json.dumps(points), now),
        )


def delete_thesis_edit(email, portfolio, ticker):
    """"Reset to research" - discards the saved edit, reverting to
    the research-driven (Company Potential / saved free-text thesis)
    points on the next read."""
    with _conn() as conn:
        conn.execute(
            "DELETE FROM portfolio_watchdog_thesis_edit "
            "WHERE email = ? AND portfolio = ? AND ticker = ?",
            (email, portfolio, ticker.upper()),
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

# TASK 133 PART B2 (Director-directed, owner-approved, 31 Dec 2026) -
# the Director's own exact 12 research fields (minus "Exit grade", dropped per below), 11 in total, and NOTHING else from
# Company Potential's own text_groups/hml_ratings/yesno_checks (which
# together hold far more fields than these 12). Each entry is
# (stable_key, director_label, source_type); `stable_key` is a fixed
# identifier for THIS module's own storage/display (edits, latest-
# check lookup) that never changes even if the Director's own label
# wording is later retyped - the LABEL is what's actually matched
# against compounder_data.json's own data (see _resolve_thesis_field()
# below), never a fixed column letter: build_compounder_data.py's own
# _cp_resolve_column() already did the real header-text-vs-letter
# resolution at BUILD time (see that function's own docstring) and
# baked the result into each item's own stable `label` field in the
# JSON - this module has no access to the raw Excel at runtime, so
# matching by that already-resolved label is the available equivalent
# of "resolve by header text, never by fixed letter" at READ time.
THESIS_POINT_FIELDS = [
    ("good_investment", "Why Is This a Good Investment?", "text_groups"),
    ("big_wave", "Big Wave to Ride", "text_groups"),
    ("inversion_angle", "Inversion Angle", "text_groups"),
    ("challenges", "Challenges", "text_groups"),
    ("risk", "Risk", "hml_ratings"),
    ("earning_forecast", "Earning Forecast", "text_groups"),
    ("forecast_plausible", "Forecasted earnings possible/plausible/probable?", "yesno_checks"),
    ("market_reality", "Market Reality", "text_groups"),
    ("source_of_income", "Source of Income", "text_groups"),
    ("breakeven_price", "Breakeven Price", "text_groups"),
    ("investment_recommendation", "Investment Recommendation", "text_groups"),
    # "Exit grade" deliberately excluded (Director-confirmed, 31 Dec
    # 2026) - TASK 112 locked the private exit grade to ONLY app.py/
    # build_compounder_data.py/compounder_ui.py (enforced by that
    # task's own test), specifically so it's never sent anywhere
    # else, AI prompts included. Not worth widening that boundary for
    # this feature.
]

# Which THESIS_POINT_FIELDS keys have already triggered a "label not
# found anywhere" warning this process - see _company_potential_
# thesis_points()'s own docstring for why this is warned once, not
# once per ticker.
_WARNED_MISSING_THESIS_LABELS = set()


def _load_compounder_data_dict():
    """The plain compounder_data.json dict, read DIRECTLY (this
    module can't import app.py - see this module's own docstring) via
    build_compounder_data's own data-dir/seed helpers, the SAME file
    app.py's _load_compounder_data() reads. {} (never raises) when
    the file is missing or unreadable."""
    try:
        import build_compounder_data
        build_compounder_data._cp_seed_from_repo_if_missing("compounder_data.json")
        path = os.path.join(build_compounder_data._cp_data_dir(), "compounder_data.json")
        if not os.path.exists(path):
            return {}
        with open(path) as f:
            return json.load(f)
    except Exception:
        return {}


def _label_seen_anywhere(data, source_type, label):
    """True if ANY ticker's own data has an item under this exact
    label, for this source_type - a proxy for "the underlying header
    still exists in the sheet" (this module has no access to the raw
    Excel headers at runtime, only the already-built JSON - see
    THESIS_POINT_FIELDS's own docstring)."""
    cp = (data.get("sections") or {}).get("Company Potential") or {}
    if source_type == "text_groups":
        for groups in (cp.get("text_groups") or {}).values():
            for g in groups:
                if any(item.get("label") == label for item in g.get("items", [])):
                    return True
        return False
    if source_type == "hml_ratings":
        return any(any(r.get("label") == label for r in ratings)
                   for ratings in (cp.get("hml_ratings") or {}).values())
    if source_type == "yesno_checks":
        return any(any(c.get("label") == label for c in checks)
                   for checks in (cp.get("yesno_checks") or {}).values())
    return False


def _resolve_thesis_field(data, ticker, label, source_type):
    """The point text for ONE of THESIS_POINT_FIELDS, for `ticker`, or
    None if this ticker's own data has no (non-empty) item under this
    label. Never guesses a position/index - an exact label match only."""
    cp = (data.get("sections") or {}).get("Company Potential") or {}
    ticker = ticker.upper()
    if source_type == "text_groups":
        for g in (cp.get("text_groups") or {}).get(ticker, []):
            for item in g.get("items", []):
                if item.get("label") == label:
                    text = (item.get("text") or "").strip()
                    return text or None
        return None
    if source_type == "hml_ratings":
        for r in (cp.get("hml_ratings") or {}).get(ticker, []):
            if r.get("label") == label:
                value = (r.get("value") or "").strip()
                return f"{label}: {value}" if value else None
        return None
    if source_type == "yesno_checks":
        for c in (cp.get("yesno_checks") or {}).get(ticker, []):
            if c.get("label") == label:
                value = (c.get("value") or "").strip()
                return f"{label}: {value}" if value else None
        return None
    return None


def _company_potential_thesis_points(ticker, log=print):
    """[{"key", "label", "text"}, ...] - ONLY the Director's own 12
    THESIS_POINT_FIELDS (never every Company Potential text-group
    item - see that constant's own docstring), for `ticker`, skipping
    any field with an empty cell. Logs a warning (never guesses) for
    any field whose label is missing from EVERY ticker's own data
    (a sign the underlying header may have been renamed/removed in
    the sheet - see _label_seen_anywhere()'s own docstring), but only
    once this whole call for the life of this process (a module-level
    cache - this module can't know the sheet changed until the next
    compounder_data.json rebuild anyway, so re-warning on every one of
    hundreds of nightly ticker checks would just be log noise for the
    same fact). [] (never raises) when the file is missing/unreadable
    or this ticker has no coverage at all under these 11 fields - the
    caller falls back to the holding's own saved free-text thesis in
    that case (see thesis_points_for_holding())."""
    data = _load_compounder_data_dict()
    if not data:
        return []
    for key, label, source_type in THESIS_POINT_FIELDS:
        if key not in _WARNED_MISSING_THESIS_LABELS and not _label_seen_anywhere(data, source_type, label):
            _WARNED_MISSING_THESIS_LABELS.add(key)
            log(f"[watchdog] thesis point field '{label}' ({key}) not found anywhere in "
                f"compounder_data.json - the Company Potential header may have been "
                f"renamed or removed")
    points = []
    for key, label, source_type in THESIS_POINT_FIELDS:
        text = _resolve_thesis_field(data, ticker, label, source_type)
        if text:
            points.append({"key": key, "label": label, "text": text})
    return points


def thesis_points_for_holding(email, portfolio, h):
    """TASK 133 PART B3 (Director-directed, owner-approved, 31 Dec
    2026) - the thesis points a results-day check (and the Holdings
    page's own "Thesis points" section) uses for one holding `h`
    (portfolio_store.get_holdings()' own row shape), in strict
    priority order:
      1. The user's OWN saved edit (get_thesis_edit()) - ALWAYS used
         once it exists, even across a compounder_data.json rebuild.
      2. The Director's own 12 Company Potential research fields
         (_company_potential_thesis_points()) when any exist for this
         ticker.
      3. The holding's own single saved free-text "thesis" field
         (same field the routine nightly brief already uses) as ONE
         point, when neither of the above exists - never an empty
         check just because a ticker hasn't been researched yet."""
    edited = get_thesis_edit(email, portfolio, h["ticker"])
    if edited is not None:
        return edited
    points = _company_potential_thesis_points(h["ticker"])
    if points:
        return points
    if (h.get("thesis") or "").strip():
        return [{"key": "saved_thesis", "label": "Thesis", "text": h["thesis"].strip()}]
    return []


def cost_this_month_usd():
    """This calendar month's real spend on WATCHDOG_RESULTS_AI_FEATURE
    alone (ai_usage_store's own existing per-feature breakdown - no
    new cost-tracking table needed)."""
    return ai_usage_store.usage_by_feature_this_month().get(
        WATCHDOG_RESULTS_AI_FEATURE, {}).get("cost_usd", 0.0)


# TASK 133 PART B5 (Director-directed, owner-approved, 31 Dec 2026) -
# replaces confirmed/challenged/unclear everywhere: each point gets
# EXACTLY one of these 3 statuses.
STATUS_HOLDING = "holding"
STATUS_WEAKENING = "weakening"
STATUS_BROKEN = "broken"
_VALID_STATUSES = (STATUS_HOLDING, STATUS_WEAKENING, STATUS_BROKEN)

_RESULTS_CHECK_SYSTEM_PROMPT = (
    "You are checking whether a company's own just-reported results still support "
    "specific, pre-existing investment thesis points an analyst wrote BEFORE those "
    "results. For EACH thesis point given, decide exactly one status: \"holding\" "
    "(the results support or are consistent with this point), \"weakening\" (the "
    "results partly go against this point, or show early warning signs - not yet a "
    "clear break), or \"broken\" (the results clearly contradict this point). Be "
    "conservative - only mark \"broken\" when the results actually conflict with the "
    "point, never for ordinary short-term noise; use \"weakening\" for anything in "
    "between. Base the reason for each point on the actual before/after results data "
    "given below - never invent a number not given to you. Return JSON only: points "
    "(one entry per thesis point given, each with label, status, reason - one short "
    "factual sentence citing the actual data)."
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
                    "status": {"type": "string", "enum": list(_VALID_STATUSES)},
                    "reason": {"type": "string"},
                },
                "required": ["label", "status", "reason"],
            },
        },
    },
    "required": ["points"],
}

# A bare number in a point's own reason text immediately followed by
# a time unit ("within 2 quarters") is a duration, never an invented
# figure - same risk/fix as TASK 131's own V2/gems validators
# (driver_engine._TIME_SPAN_RE there). TASK 131 lives on its own,
# not-yet-merged review branch (task131-review) and this task's own
# base doesn't have that shared regex yet, so this is a deliberate,
# temporary local duplicate - NOT a new 2nd implementation meant to
# diverge; once both branches merge, this should be replaced with an
# import of the shared driver_engine._TIME_SPAN_RE instead.
_TIME_UNIT_WORDS = ("days", "day", "weeks", "week", "months", "month",
                     "quarters", "quarter", "years", "year", "yrs", "yr")
_TIME_UNIT_PATTERN = "|".join(_TIME_UNIT_WORDS)
_TIME_SPAN_RE = re.compile(
    rf"(?<!\d)-?\d+(?:\.\d+)?(?:\s*[-\u2013\u2014]\s*-?\d+(?:\.\d+)?)?[-\s]+(?:{_TIME_UNIT_PATTERN})\b",
    re.IGNORECASE)
_BARE_NUMBER_RE = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w])")


def _allowed_numbers_for_results_check(event):
    """Every real figure the prompt actually gives the model for one
    results-day check - before/after Health scores plus any bare
    number already present in the event's own what_moved strings
    (those are pre-computed factual lines this module wrote itself,
    never AI-authored, so trusting their own numbers as "allowed" is
    safe)."""
    allowed = set()
    before, after = event.get("before") or {}, event.get("after") or {}
    for v in (before.get("overall"), after.get("overall")):
        if isinstance(v, (int, float)):
            allowed.add(round(float(v), 2))
    for m in (event.get("what_moved") or []):
        for match in _BARE_NUMBER_RE.finditer(m or ""):
            allowed.add(round(float(match.group(0)), 2))
    return allowed


def _validate_results_check_output(points, allowed_numbers, tolerance=0.01):
    """TASK 133 PART B5 - rejects (and the caller logs) any point
    whose own reason contains a number not in `allowed_numbers` - the
    SAME idea as temp_setback_v2_ai_engine.py's own number-invention
    guard, applied to this module's own different output shape. A
    small integer (<=3, e.g. "2 quarters" with the unit already
    masked out by _TIME_SPAN_RE) is exempt, same convention as every
    other number-check in this codebase."""
    for p in points:
        if p.get("status") not in _VALID_STATUSES:
            return False, f"invalid status {p.get('status')!r} for point {p.get('label')!r}"
        reason = p.get("reason") or ""
        masked = _TIME_SPAN_RE.sub(" ", reason)
        for match in _BARE_NUMBER_RE.finditer(masked):
            n = float(match.group(0))
            if abs(n) <= 3:
                continue
            if not any(abs(n - a) <= max(tolerance * abs(a), tolerance) for a in allowed_numbers):
                return False, f'invented number: {match.group(0)} (in point "{p.get("label")}": "{reason}")'
    return True, None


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
        lines.append(f"{i}. {p.get('label')}: {p.get('text')}")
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
    budget" design. Creates NO alert/bell entry and writes NO check
    record itself - the caller (run_results_day_thesis_checks() or
    the admin "Thesis check test" panel) owns those side effects, so
    this same function doubles as the admin test's own $0-side-effect
    pipeline call. Returns {"ok", "points": [{"label","status",
    "reason"}], "cost_usd", "error", "rejected"} - "rejected" (TASK
    134, Director-directed, owner-approved, 31 Dec 2026) is True ONLY
    for a genuine AI-answer rejection (invalid JSON or a validator
    failure) - never for the cap/gate/no-points paths, which are a
    DIFFERENT kind of skip (the caller's own cap/gate counters, not
    an "AI answer rejected" alert)."""
    if not points:
        return {"ok": False, "error": "no thesis points to check", "points": [], "rejected": False}
    if cost_this_month_usd() >= WATCHDOG_RESULTS_MONTHLY_CAP_USD:
        log(f"[watchdog] results-day thesis check for {ticker} skipped - "
            f"${WATCHDOG_RESULTS_MONTHLY_CAP_USD:.2f}/month cap reached")
        return {"ok": False, "error": "monthly cost cap reached", "points": [], "rejected": False}
    allowed, gate_msg, _tier = ai_gate.check(email, WATCHDOG_RESULTS_AI_FEATURE)
    if not allowed:
        return {"ok": False, "error": gate_msg, "points": [], "rejected": False}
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
        return {"ok": False, "error": result["error"], "points": [], "cost_usd": result["cost_usd"],
                "rejected": False}
    try:
        parsed = json.loads(result["text"])
    except Exception as e:
        return {"ok": False, "error": f"invalid JSON: {e}", "points": [], "cost_usd": result["cost_usd"],
                "rejected": True}
    out_points = parsed.get("points") or []
    valid, reason = _validate_results_check_output(out_points, _allowed_numbers_for_results_check(event))
    if not valid:
        log(f"[watchdog] results-day thesis check for {ticker} rejected: {reason}")
        return {"ok": False, "error": reason, "points": [], "cost_usd": result["cost_usd"], "rejected": True}
    return {"ok": True, "points": out_points, "cost_usd": result["cost_usd"], "error": None, "rejected": False}


def run_admin_thesis_check_test(ticker, log=print):
    """TASK 133 PART B8 (Director-directed, owner-approved, 31 Dec
    2026) - "Thesis check test": runs the REAL pipeline for one ticker
    using its latest stored results event, EVEN IF that event has
    already been thesis-checked (bypasses _thesis_check_done()'s own
    gate on purpose - this is a review/diagnostic tool, not the
    nightly run), using the Company Potential research points ONLY
    (never a specific user's own saved edit - there's no single user
    context in an owner-only admin tool). Creates NO alert/bell entry
    and writes NO check record (check_thesis_points_against_results()
    itself has no such side effects - see its own docstring). Returns
    {"ok", "ticker", "event", "points", "cost_usd", "error"}."""
    event = results_store.recent_event_for_ticker(ticker, within_days=3650)
    if not event:
        return {"ok": False, "error": "no results event on file for this ticker",
                "ticker": ticker, "event": None, "points": [], "cost_usd": 0.0}
    points = _company_potential_thesis_points(ticker, log=log)
    if not points:
        return {"ok": False, "error": "no Company Potential thesis points for this ticker",
                "ticker": ticker, "event": event, "points": [], "cost_usd": 0.0}
    check = check_thesis_points_against_results(ai_gate.owner_email(), ticker, points, event, log=log)
    return {"ok": check["ok"], "ticker": ticker, "event": event, "points": check.get("points") or [],
            "cost_usd": check.get("cost_usd", 0.0), "error": check.get("error")}


def run_results_day_thesis_checks(log=print):
    """TASK 121E/133 PART B's own nightly entry point - for every
    ticker held in an AI-watchdog-opted-in portfolio with a fresh
    (within RESULTS_EVENT_FRESH_WITHIN_DAYS days), not-yet-thesis-
    checked results event, runs ONE check_thesis_points_against_
    results() call. PART B1: when WATCHDOG_THESIS_LIVE is off
    (default), only the OWNER's own holdings are checked at all -
    other opted-in users' holdings are skipped entirely until the
    switch is on. PART B6: a successful check ALWAYS adds one owner-
    bell entry (via owner_alerts_store) when the OWNER holds the
    ticker checked (never for a ticker the owner doesn't hold, even
    if other users do) - red/high priority if any point came back
    "broken", normal otherwise - and sends push (push_send, the SAME
    delivery channel the routine brief already uses) to EVERY opted-
    in holder of that ticker when any point is "weakening" or
    "broken". PART B7: if the monthly cost cap is hit for ANY ticker
    this run, adds exactly ONE owner-bell note for the whole run (not
    once per skipped ticker). Returns {"checked", "any_broken",
    "any_weakening", "skipped_no_points", "skipped_cap_or_gate",
    "errors"}."""
    summary = {"checked": 0, "any_broken": 0, "any_weakening": 0, "skipped_no_points": 0,
               "skipped_cap_or_gate": 0, "errors": 0}
    if not ai_client.available():
        return summary
    owners = portfolio_store.list_portfolio_owners()
    if not owners:
        return summary

    owner_email = next((e for e, _p in owners if ai_gate.is_owner(e)), None)
    if not WATCHDOG_THESIS_LIVE:
        owners = [(e, p) for e, p in owners if ai_gate.is_owner(e)]
        if not owners:
            return summary

    # ticker -> [(email, portfolio, holding), ...] - every opted-in
    # holder still in scope above, so one results event is checked
    # ONCE per ticker (never once per holder) but still notifies every
    # in-scope holder who owns it.
    holders_by_ticker = {}
    for email, portfolio in owners:
        for h in portfolio_store.get_holdings(email, portfolio):
            holders_by_ticker.setdefault(h["ticker"].upper(), []).append((email, portfolio, h))

    site = _cfg()["site"]
    push_configured = push_send.is_configured()
    cap_reached_this_run = False
    # TASK 134 (Director-directed, owner-approved, 31 Dec 2026) - item
    # 3: (ticker, reason) for every check["rejected"] (a genuine AI-
    # answer rejection, never a cap/gate/no-points skip - see check_
    # thesis_points_against_results()'s own docstring for that split).
    rejected_with_reasons = []

    for ticker, holder_rows in holders_by_ticker.items():
        try:
            event = results_store.recent_event_for_ticker(ticker, within_days=RESULTS_EVENT_FRESH_WITHIN_DAYS)
            if not event:
                continue
            if _thesis_check_done(ticker, event["report_date"]):
                continue
            first_email, first_portfolio, h = holder_rows[0]
            points = thesis_points_for_holding(first_email, first_portfolio, h)
            if not points:
                summary["skipped_no_points"] += 1
                _record_thesis_check(ticker, event["report_date"], [], False, False)
                continue
            # Billed to the FIRST holder's own ai_gate quota - the one
            # call's own cost already counts fully against the site-
            # wide WATCHDOG_RESULTS_MONTHLY_CAP_USD regardless of which
            # user's own pool records it; this is a company-level
            # check shared across every holder, not a per-user spend
            # (and, since points come from the FIRST holder's own view,
            # a different holder's own saved edit for the SAME ticker
            # does not change which points get checked this run).
            check = check_thesis_points_against_results(first_email, ticker, points, event, log=log)
            if not check["ok"]:
                summary["skipped_cap_or_gate"] += 1
                if check["error"] == "monthly cost cap reached":
                    cap_reached_this_run = True
                if check.get("rejected"):
                    rejected_with_reasons.append((ticker, check["error"]))
                log(f"[watchdog] results-day thesis check for {ticker} skipped: {check['error']}")
                continue
            summary["checked"] += 1
            out_points = check["points"]
            any_broken = any(p.get("status") == STATUS_BROKEN for p in out_points)
            any_weakening = any(p.get("status") == STATUS_WEAKENING for p in out_points)
            _record_thesis_check(ticker, event["report_date"], out_points, any_broken, any_weakening)
            if any_broken:
                summary["any_broken"] += 1
            elif any_weakening:
                summary["any_weakening"] += 1

            owner_holds_this = owner_email and any(e == owner_email for e, _p, _h in holder_rows)
            if owner_holds_this:
                status_line = ", ".join(f"{p.get('label')}={p.get('status')}" for p in out_points)
                owner_alerts_store.add_alert(
                    source="watchdog_results",
                    text=f"{ticker} thesis check: {status_line}",
                    priority=owner_alerts_store.PRIORITY_HIGH if any_broken else owner_alerts_store.PRIORITY_NORMAL,
                    link=f"{site}/deep-dive?ticker={ticker}",
                )

            if not (any_broken or any_weakening):
                continue
            if push_configured:
                for email, _portfolio, _h in holder_rows:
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

    if cap_reached_this_run:
        # TASK 134 (Director-directed, owner-approved, 31 Dec 2026) -
        # replaces this feature's own ad-hoc alert with the shared
        # source="cost_cap" helper (HIGH priority, one entry per
        # feature per month) every capped AI feature now uses.
        owner_alerts_store.alert_cost_cap_reached(
            "Watchdog thesis check", WATCHDOG_RESULTS_MONTHLY_CAP_USD, cost_this_month_usd(), log=log)

    # TASK 134 item 3: ONE entry per job run (never per ticker).
    if rejected_with_reasons:
        owner_alerts_store.alert_ai_rejected(
            "Watchdog thesis check", len(rejected_with_reasons),
            summary["checked"] + len(rejected_with_reasons), rejected_with_reasons, log=log)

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
                # TASK 133 PART B6 (Director-directed, owner-approved,
                # 31 Dec 2026): "Nightly brief and results-day check
                # both add entries for the owner's holdings" - the
                # admin bell is owner-only (see owner_alerts_store.py's
                # own docstring), so this only ever fires for the
                # owner's own portfolios, never every opted-in user's.
                if ai_gate.is_owner(email):
                    try:
                        owner_alerts_store.add_alert(
                            source="watchdog_nightly",
                            text=f"Watchdog brief: {ticker} - {result['text'][:140]}",
                            priority=owner_alerts_store.PRIORITY_NORMAL,
                            link=f"{site}/deep-dive?ticker={ticker}",
                        )
                    except Exception as e:
                        log(f"[watchdog] {_safe_email}/{ticker}: owner bell alert failed: {e}")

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
