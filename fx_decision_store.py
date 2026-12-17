"""
fx_decision_store.py

TASK 97d (Director/owner-directed, 12 Dec 2026, URGENT valuation-
consistency fix) - a tiny persisted cache of the last CONFIRMED
verify_statement_currency() decision ("skip" or "convert" - the two
branches reached with real evidence, a statement revenue actually
compared against info["totalRevenue"]) per ticker.

Root cause this exists to close: fcf_valuation_engine.verify_statement_
currency() defaults to "convert_unverified" whenever it has no evidence
THIS call - income_df is None/empty, or info["totalRevenue"] is missing -
even when an EARLIER call, on a different page/path, for the SAME
ticker, already confirmed the real answer with real revenue data. Live
12 Dec 2026: VALE's Fair Value tab (auto_compounder_engine, a fresh
fundamentals_data.get_bundle() fetch every time) correctly resolved
"skip" (its statements are genuinely already in listing currency), while
the SAME night's nightly scan path (nightly_scan.analyze_ticker_lite(),
whose own income_df is only fetched when fcf_valuation_engine.needs_
oneoff_check() happens to fire) had no income_df at all and defaulted to
"convert_unverified" - wrongly shrinking VALE's FCF by the full USD/BRL
rate on that path, same root shape as TASK 97's own original VALE bug.

One row per ticker, latest-confirmed-decision-only (never a history) -
same "latest values only" shape as rising_stars_store.rising_stars_
income_fetch_failures. REBUILDABLE (db_backup_engine.REBUILDABLE_TABLES):
a missing/stale row only ever means "no persisted fallback yet", never a
correctness problem worth backing up - the next genuinely-evidenced call
on any path re-confirms and re-writes it.

Callers never touch SQL directly - see record_confirmed_decision()/
get_confirmed_decision() below, both called only from fcf_valuation_
engine.verify_statement_currency().
"""

import os
import sqlite3
from datetime import datetime, timezone


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


DB_PATH = os.path.join(_data_dir(), "stocksdeepdive.db")

# The only two decisions verify_statement_currency() ever reaches WITH
# real evidence (a resolvable ratio) - "convert_unverified"/"convert_
# ambiguous" are both reached specifically for LACK of (or ambiguous)
# evidence, so persisting either of those would just be re-persisting
# a guess as if it were confirmed fact. See record_confirmed_decision()'s
# own guard below.
_CONFIRMED_DECISIONS = ("skip", "convert")

# TASK 103 (16 Dec 2026, Director-directed): bumped when the DECISION
# RULE itself changes (not when a column is merely added) - see
# _migrate_rule_version_2() below, the migration this version triggers.
CURRENT_RULE_VERSION = 2

# Intentionally WIDER than this module's own live decision-band
# constants (fcf_valuation_engine._FX_SKIP_BAND_LOW/_HIGH = 0.5-2.0) -
# a safety margin so the one-time migration below drops every
# persisted "skip" that COULD plausibly have been reached under the
# near-1-fx ambiguity TASK 103's new rule targets, even one just
# outside that live band, rather than trusting the exact boundary.
_MIGRATION_AMBIGUOUS_LOW = 0.4
_MIGRATION_AMBIGUOUS_HIGH = 2.4


def _migrate_rule_version_2(conn):
    """One-time, idempotent (only rows with rule_version IS NULL - i.e.
    never migrated - are touched; every row this writes gets a real
    rule_version, so a re-run is a cheap no-op once the table is caught
    up) migration for TASK 103's near-1-fx fractional-evidence gate.

    A persisted "skip" decided under the OLD band-only rule is no
    longer trustworthy if its own ratio sits where the NEW rule could
    have reached "convert_ambiguous" instead (FRES.L/ATG.L/HOC.L/RPI.L/
    VOF.L/RYM.AX/VUL.AX-shaped) - those rows are dropped outright,
    re-decided fresh at the next real-evidence call, same as a ticker
    that was never confirmed. A "skip" with no persisted ratio (NULL)
    is dropped the same way - there's no way to tell it apart from one
    of those without re-evidencing it. Every other old row - every
    "convert" (the new rule never changes that branch), and any "skip"
    whose ratio is far enough from 1 that the new rule changes nothing
    for it (VALE's 0.1779 included) - is kept and simply re-stamped to
    CURRENT_RULE_VERSION."""
    rows = conn.execute(
        "SELECT ticker, decision, ratio FROM fx_decision_confirmed WHERE rule_version IS NULL"
    ).fetchall()
    for ticker, decision, ratio in rows:
        if decision == "skip" and (
            ratio is None or _MIGRATION_AMBIGUOUS_LOW <= ratio <= _MIGRATION_AMBIGUOUS_HIGH
        ):
            conn.execute("DELETE FROM fx_decision_confirmed WHERE ticker = ?", (ticker,))
        else:
            conn.execute(
                "UPDATE fx_decision_confirmed SET rule_version = ? WHERE ticker = ?",
                (CURRENT_RULE_VERSION, ticker),
            )
    if rows:
        conn.commit()


def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS fx_decision_confirmed (
            ticker TEXT PRIMARY KEY,
            decision TEXT NOT NULL,
            ratio REAL,
            confirmed_at TEXT NOT NULL
        )"""
    )
    # TASK 103 (16 Dec 2026): guarded ALTERs, same pattern rising_stars_
    # store.py/blog_store.py/portfolio_store.py already use - sqlite
    # has no "ADD COLUMN IF NOT EXISTS"; each is a no-op once the
    # column is already there (an already-deployed DB from before this
    # task reaches this exact path every call until it's added once).
    for _col_sql in (
        "ALTER TABLE fx_decision_confirmed ADD COLUMN fx REAL",
        "ALTER TABLE fx_decision_confirmed ADD COLUMN fin_ccy TEXT",
        "ALTER TABLE fx_decision_confirmed ADD COLUMN list_ccy TEXT",
        "ALTER TABLE fx_decision_confirmed ADD COLUMN rule_version INTEGER",
    ):
        try:
            conn.execute(_col_sql)
        except sqlite3.OperationalError:
            pass
    _migrate_rule_version_2(conn)
    return conn


def record_confirmed_decision(
    ticker, decision, ratio=None, fx=None, fin_ccy=None, list_ccy=None, now_iso=None,
):
    """Persists `decision` for `ticker`, REPLACING any prior row (latest
    confirmed decision only) - a no-op (returns False) when `decision`
    isn't one of the two evidence-backed values in _CONFIRMED_DECISIONS,
    so a caller can call this unconditionally on every verify_statement_
    currency() result without its own branch to guard the write. Returns
    True when it actually wrote a row. TASK 103: also stores the fx rate
    and currency pair this decision was made against (fx/fin_ccy/
    list_ccy) and the rule_version it was decided under, so a future
    rule change can migrate or audit old rows without re-fetching
    anything."""
    if not ticker or decision not in _CONFIRMED_DECISIONS:
        return False
    confirmed_at = now_iso or datetime.now(timezone.utc).isoformat()
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO fx_decision_confirmed "
            "(ticker, decision, ratio, confirmed_at, fx, fin_ccy, list_ccy, rule_version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(ticker) DO UPDATE SET decision=excluded.decision, "
            "ratio=excluded.ratio, confirmed_at=excluded.confirmed_at, "
            "fx=excluded.fx, fin_ccy=excluded.fin_ccy, list_ccy=excluded.list_ccy, "
            "rule_version=excluded.rule_version",
            (
                ticker.upper(), decision, ratio, confirmed_at,
                fx, fin_ccy, list_ccy, CURRENT_RULE_VERSION,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return True


def get_confirmed_decision(ticker):
    """Returns {"decision": "skip"|"convert", "ratio": float|None,
    "confirmed_at": iso_str, "fx": float|None, "fin_ccy": str|None,
    "list_ccy": str|None, "rule_version": int|None} for `ticker`, or
    None when nothing has ever been confirmed for it. No staleness
    check here, deliberately - a financialCurrency-vs-listing-currency
    mismatch (or its absence) is a standing fact about how a company
    reports, not something that goes stale the way a price or a cached
    statement does; the moment any path gets real evidence again, it
    overwrites this row with a fresh confirmed_at, same as before."""
    if not ticker:
        return None
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT decision, ratio, confirmed_at, fx, fin_ccy, list_ccy, rule_version "
            "FROM fx_decision_confirmed WHERE ticker = ?",
            (ticker.upper(),),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return {
        "decision": row[0],
        "ratio": row[1],
        "confirmed_at": row[2],
        "fx": row[3],
        "fin_ccy": row[4],
        "list_ccy": row[5],
        "rule_version": row[6],
    }
