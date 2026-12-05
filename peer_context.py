"""
peer_context.py

Services batch 2, Part 2 (2026-09-01): "Peer context on the Deep Dive" -
percentile ranks and closest peers for a ticker, computed ENTIRELY from
already-saved overnight scan tables (scan_store.load_scan) - no live
network calls of any kind, so this is cheap enough to compute on every
Deep Dive page view (app.py additionally wraps the call in a short-TTL
st.cache_data, since a repeat view of the same ticker within a few
minutes shouldn't re-read every scan file from disk again).

Both the ticker's own numbers and every peer's numbers come from the SAME
overnight scan row shape (nightly_scan.analyze_ticker_lite()'s own field
names - "Long Score", "Quality", "Moat", "MOS %", "Psychology", "Sector"),
so a percentile is always comparing like with like - never a live,
just-computed Deep Dive figure against a stale overnight one for
everyone else. "Sector" is a Part 2 addition to those rows (see
nightly_scan.py's own comment on _attach_moat/run_universe_scan) - a scan
saved before this shipped simply has no Sector on any row yet, which this
module treats as "sector context not available", never a crash (see
compute()'s own "if sector" branches).

A ticker that isn't a member of any loaded universe's LAST scan simply
has no peer context yet - see compute()'s own "not_scanned" case. Two
different real-world situations collapse into that one case by
construction, not by a special check: an ETF/fund (the equity-index
constituent lists this site scans never include funds in the first
place, so one is never a scan row to begin with) and a stock whose home
universe genuinely hasn't been scanned yet. app.py tells these apart at
the UI layer BEFORE ever calling this module for a fund (hiding the
block entirely, via the same moat_engine._is_fund() check the Moat Score
itself already relies on) - so in practice this module's own
"not_scanned" case is reached only by the second, genuine situation.
"""

import fundamentals_data
import scan_store
import scanner_engine

# Preferred universe search order per market - "the ticker's home
# universe" per the spec, tried in order until one is found whose LAST
# saved scan actually contains this ticker.
_AU_PRIORITY = ["ASX 300", "ASX 200", "All Ordinaries", "ASX Small Ordinaries"]
_US_PRIORITY = ["S&P 500", "S&P 1500", "Nasdaq 100",
                "Russell 1000", "S&P 400 MidCap", "Small Caps (S&P 600)",
                "Russell 2000"]
# 9 Sep 2026: "Dow Jones 30" removed - that universe was pulled from
# USA_UNIVERSES (scanner_engine.py) since its scraper never resolved any
# tickers in production; it would never have matched here anyway.

# Lists & display Commit 3 (3 Oct 2026, Director-directed): "a stock is
# compared with companies from its OWN country's universes" - the exact
# same process ASX tickers already get above, extended to UK/Canada/
# Japan. These three universe pairs are PRIVATE by default (see scan_
# store.is_private_universe()) - compute() below checks that live,
# BEFORE ever calling scan_store.load_scan() for one of them, so a
# private universe's rows are never read into this (public) code path
# at all, not merely hidden after the fact. The moment Andrew removes
# one of these names from PRIVATE_UNIVERSES, this same code starts
# serving real peer context for that market with no further change -
# is_private_universe() re-reads the env var on every call.
_UK_PRIORITY = ["FTSE 100", "FTSE 250"]
_CA_PRIORITY = ["TSX 60", "TSX Composite"]
_JP_PRIORITY = ["Nikkei 225", "TOPIX 500"]

# Proposal 4 of the Director's numbered fix-proposal round (8 Oct 2026,
# instruction_health_fixes_chart_and_new_markets.md PART 3 STEP 3.2):
# the five European markets PART 6 loaded as private universes
# (scan_store._DEFAULT_PRIVATE_UNIVERSES) had NO entry here at all, so
# market_for() fell through to its own "else USA" default for every
# .DE/.PA/.AS/.SW/.ST ticker - meaning a German/French/Dutch/Swiss/
# Swedish company would have been peer-ranked against S&P 500/Nasdaq
# 100/... (all PUBLIC universes), a real bug this fix closes. Each
# country gets its OWN peer group, one universe each - never lumped
# into one shared "Europe" bucket (a German company's own closest
# peers are other DAX members, not a Swedish one) - same one-country,
# one-priority-list shape as every other market above. Since DAX/
# CAC 40/AEX/SMI/OMX Stockholm 30 are ALL still private today, compute()'s
# own existing "every universe for this market is private -> no peer
# context" check (just below) already covers these five automatically -
# no new gating code needed; the moment Andrew makes one of these
# universes public, this same code starts serving real peer context
# for that one market, exactly like UK/CA/JP before it.
_DE_PRIORITY = ["DAX"]
_FR_PRIORITY = ["CAC 40"]
_NL_PRIORITY = ["AEX"]
_CH_PRIORITY = ["SMI"]
_SE_PRIORITY = ["OMX Stockholm 30"]
# TASK 93 (Director-directed, 4 Dec 2026): Oslo All Share - "same
# treatment as OMX Stockholm 30 everywhere" per the Director's own
# instruction, same one-country/one-priority-list shape as every
# market above.
_NO_PRIORITY = ["Oslo All Share"]


def market_for(ticker):
    """"United Kingdom"/"Canada"/"Japan"/"Australia"/"Germany"/
    "France"/"Netherlands"/"Switzerland"/"Sweden"/"Norway"/"USA" by
    ticker suffix (.L/.TO/.T/.AX/.DE/.PA/.AS/.SW/.ST/.OL, else USA) -
    the one place this module (and this task's own instruction)
    decides which country's universes a ticker belongs to. A UK/
    Canadian/Japanese/European ticker must never be ranked against US
    or ASX universes - see compute()'s own dispatch, which uses this
    instead of the old is_au-only two-way check."""
    t = (ticker or "").upper()
    if t.endswith(".AX"):
        return "Australia"
    if t.endswith(".L"):
        return "United Kingdom"
    if t.endswith(".TO"):
        return "Canada"
    if t.endswith(".T"):
        return "Japan"
    if t.endswith(".DE"):
        return "Germany"
    if t.endswith(".PA"):
        return "France"
    if t.endswith(".AS"):
        return "Netherlands"
    if t.endswith(".SW"):
        return "Switzerland"
    if t.endswith(".ST"):
        return "Sweden"
    if t.endswith(".OL"):
        return "Norway"
    return "USA"


_MARKET_PRIORITY = {
    "Australia": _AU_PRIORITY,
    "United Kingdom": _UK_PRIORITY,
    "Canada": _CA_PRIORITY,
    "Japan": _JP_PRIORITY,
    "Germany": _DE_PRIORITY,
    "France": _FR_PRIORITY,
    "Netherlands": _NL_PRIORITY,
    "Switzerland": _CH_PRIORITY,
    "Sweden": _SE_PRIORITY,
    "Norway": _NO_PRIORITY,
    "USA": _US_PRIORITY,
}
_MARKET_ALL_UNIVERSES = {
    "Australia": scanner_engine.AUSTRALIA_UNIVERSES,
    "United Kingdom": _UK_PRIORITY,
    "Canada": _CA_PRIORITY,
    "Japan": _JP_PRIORITY,
    "Germany": _DE_PRIORITY,
    "France": _FR_PRIORITY,
    "Netherlands": _NL_PRIORITY,
    "Switzerland": _CH_PRIORITY,
    "Sweden": _SE_PRIORITY,
    "Norway": _NO_PRIORITY,
    "USA": scanner_engine.USA_UNIVERSES,
}

# (scan row field, public percentile key) - all five are "higher = better"
# in this app's own convention (Psychology included: fear enters with a
# positive sign, see site_content.py's methodology text), so none of them
# needs inverting before ranking.
_METRICS = [
    ("Long Score", "value_score"),
    ("Quality", "quality"),
    ("Moat", "moat"),
    ("MOS %", "mos"),
    ("Psychology", "psychology"),
]

PEER_TABLE_SIZE = 5


def _percentile(value, population):
    """0-100, higher = better - the standard percentile-rank formula,
    ties split down the middle: (count strictly below + 0.5 * count
    equal) / total * 100. `population` is expected to include the row
    `value` itself came from (same as every other row) rather than being
    pre-filtered to exclude it - its self-match is exactly one of the
    "equal" ties, which the 0.5 weighting already treats correctly, so
    there's no separate self-exclusion step needed. None values in
    `population` are dropped before ranking; returns None if `value`
    itself is None or nothing usable remains to rank against."""
    others = [v for v in population if v is not None]
    if value is None or not others:
        return None
    below = sum(1 for v in others if v < value)
    equal = sum(1 for v in others if v == value)
    return round(((below + 0.5 * equal) / len(others)) * 100, 1)


def _find_in_universe(ticker, universe):
    """(payload, row) for `ticker` inside `universe`'s last saved scan, or
    (None, None) if that universe has no scan, or the scan doesn't
    contain this ticker."""
    payload = scan_store.load_scan(universe)
    if not payload:
        return None, None
    for row in payload["rows"]:
        if (row.get("Ticker") or "").upper() == ticker:
            return payload, row
    return None, None


def _locate(ticker, priority, all_universes):
    """(universe_name, payload, row) - tries `priority` in order first
    (the ticker's likely "home" universe), then falls back to checking
    every OTHER universe scanner_engine knows about for this market and
    taking the LARGEST (by row count) whose last scan actually contains
    the ticker, per the spec's "else the largest one containing it".
    (None, None, None) if nothing has this ticker at all."""
    for u in priority:
        payload, row = _find_in_universe(ticker, u)
        if row is not None:
            return u, payload, row

    best = (None, None, None)
    best_size = -1
    for u in all_universes:
        if u in priority:
            continue
        payload, row = _find_in_universe(ticker, u)
        if row is not None and len(payload["rows"]) > best_size:
            best = (u, payload, row)
            best_size = len(payload["rows"])
    return best


def _closest_peers(ticker, own_row, rows, sector):
    """Up to PEER_TABLE_SIZE closest peers: same sector, nearest by market
    cap - a per-candidate PEEK at whatever fundamentals bundle is already
    cached for it (fundamentals_data.peek_cached_market_cap() - no
    network call, ever). Falls back to nearest-by-Quality when this
    ticker's OWN market cap isn't cached (nothing to measure distance
    from). A candidate peer with no cached cap of its own (in the
    market-cap branch) sorts to the back rather than being dropped, so a
    thin fundamentals cache never shrinks the peer list below what
    sector membership alone would give.

    Fix (2026-09-02, live: OCL.AX had no Closest peers at all) - the ASX
    300 constituent source often has no Sector column whatsoever, and
    this used to short-circuit to an empty list the moment sector was
    missing, before ever looking at the universe. Falls back to the
    WHOLE SAME UNIVERSE, ranked by nearest Quality (never market cap,
    per spec - there's no sector to narrow the candidate pool by here,
    so cap-distance alone would be a much weaker "closest" signal than
    it is within a sector), when sector is missing. Returns
    (peers, source_label) now instead of a bare list, so the caller can
    show an accurate caption instead of one that always says "same
    sector" even when this fallback is what actually ran."""
    if sector:
        candidates = [
            r for r in rows
            if r.get("Sector") == sector and (r.get("Ticker") or "").upper() != ticker
        ]
        source_label = "same sector, nearest by size."
    else:
        candidates = [r for r in rows if (r.get("Ticker") or "").upper() != ticker]
        source_label = "same universe, nearest by quality."
    if not candidates:
        return [], source_label

    own_cap = fundamentals_data.peek_cached_market_cap(ticker) if sector else None
    if own_cap:
        def _key(r):
            cap = fundamentals_data.peek_cached_market_cap(r.get("Ticker"))
            return (1, 0.0) if cap is None else (0, abs(cap - own_cap))
        candidates.sort(key=_key)
    else:
        own_quality = own_row.get("Quality")
        def _key(r):
            q = r.get("Quality")
            return (1, 0.0) if (q is None or own_quality is None) else (0, abs(q - own_quality))
        candidates.sort(key=_key)

    peers = []
    for r in candidates[:PEER_TABLE_SIZE]:
        peers.append({
            "ticker": r.get("Ticker"),
            "price": r.get("Price"),
            "intrinsic_value": r.get("Intrinsic Value"),
            "mos": r.get("MOS %"),
            "value_score": r.get("Long Score"),
            "quality": r.get("Quality"),
            "moat": r.get("Moat"),
        })
    return peers, source_label


def attach_percentiles(rows):
    """Batch equivalent of compute()'s own per-metric percentile step,
    called ONCE per nightly universe scan (nightly_scan.run_universe_scan,
    right before scan_store.save_scan) rather than per Deep Dive view -
    every row in a freshly-scanned universe needs percentiles against the
    SAME population, so it's computed once here and stored on each row as
    row["Percentiles"], in the same {"universe": .., "sector": ..} shape
    per metric that compute() returns. This is what actually reaches
    snapshot_store/the public API/MCP (see snapshot_store._PUBLIC_FIELD_MAP's
    "Percentiles" entry) - compute() (used live by the Deep Dive page)
    recomputes independently from the same saved rows, so the two are
    always numerically identical, never a separate, driftable calculation.

    Mutates every dict in `rows` in place (adds "Percentiles"); also
    returns `rows` for convenience. Rows with no Sector get
    {"universe": .., "sector": None} for every metric, same convention
    compute() uses."""
    universe_values = {field: [r.get(field) for r in rows] for field, _ in _METRICS}

    sector_groups = {}
    for row in rows:
        sec = row.get("Sector")
        if sec:
            sector_groups.setdefault(sec, []).append(row)
    sector_values = {
        sec: {field: [r.get(field) for r in group] for field, _ in _METRICS}
        for sec, group in sector_groups.items()
    }

    for row in rows:
        sector = row.get("Sector")
        row["Percentiles"] = {
            key: {
                "universe": _percentile(row.get(field), universe_values[field]),
                "sector": (_percentile(row.get(field), sector_values[sector][field])
                           if sector else None),
            }
            for field, key in _METRICS
        }
    return rows


def compute(ticker):
    """
    Percentile context + closest peers for `ticker`, purely from the last
    saved overnight scan(s) - see this module's own docstring.

    Returns either:
        {"available": False, "reason": "not_scanned"}
    or:
        {"available": True,
         "universe": str, "generated_at_label": str | None,
         "sector": str | None,
         "percentiles": {
             "value_score": {"universe": float | None, "sector": float | None},
             "quality":     {...}, "moat": {...}, "mos": {...},
             "psychology":  {...},
         },
         "peers": [
             {"ticker", "price", "intrinsic_value", "mos", "value_score",
              "quality", "moat"},
             ...  # up to PEER_TABLE_SIZE
         ],
         "peer_source": str,  # "same sector, nearest by size." or, when
                               # this ticker has no Sector on its scan
                               # row, "same universe, nearest by
                               # quality." (Fix 2026-09-02)
        }
    """
    ticker = (ticker or "").strip().upper()
    if not ticker:
        return {"available": False, "reason": "not_scanned"}

    market = market_for(ticker)
    priority = _MARKET_PRIORITY[market]
    all_universes = _MARKET_ALL_UNIVERSES[market]

    # Lists & display Commit 3 (3 Oct 2026, Director-directed): while
    # this ticker's own market's universes are all private, the public
    # Deep Dive page shows no peer context for it at all - checked here,
    # BEFORE _locate() ever calls scan_store.load_scan() for one of
    # these universe names, so a private universe's rows are never read
    # on this path in the first place (not merely hidden after a read -
    # "never reads private scan rows into a public page", per this
    # task's own instruction). A market with a MIX of private/public
    # universes (not the current case for UK/CA/JP, which are either
    # all-private or all-public together) would still work correctly:
    # this only short-circuits when EVERY universe for this market is
    # private, so _locate()'s own ordinary default-deny reads (via
    # scan_store.load_scan()'s own allow_private=False default) remain
    # the gate for a partially-private market, exactly as for any other
    # universe today.
    if market != "USA" and all(scan_store.is_private_universe(u) for u in priority):
        return {"available": False, "reason": "private_market"}

    universe, payload, own_row = _locate(ticker, priority, all_universes)
    if own_row is None:
        return {"available": False, "reason": "not_scanned"}

    rows = payload["rows"]
    sector = own_row.get("Sector") or None
    sector_rows = [r for r in rows if sector and r.get("Sector") == sector]

    percentiles = {}
    own_values = {}
    for field, key in _METRICS:
        own_value = own_row.get(field)
        own_values[key] = own_value
        percentiles[key] = {
            "universe": _percentile(own_value, [r.get(field) for r in rows]),
            "sector": (_percentile(own_value, [r.get(field) for r in sector_rows])
                       if sector else None),
        }

    peers, peer_source = _closest_peers(ticker, own_row, rows, sector)
    return {
        "available": True,
        "universe": universe,
        "generated_at_label": payload.get("generated_at_label"),
        "sector": sector,
        "percentiles": percentiles,
        # The SAME row values the percentiles above were actually computed
        # from (this scan's own stored figures) - the UI should label a
        # chip with this, not a fresher live-computed number, so the
        # percentile shown always describes the value shown next to it.
        "own_values": own_values,
        "peers": peers,
        # "same sector, nearest by size." or (Fix 2026-09-02, no-Sector
        # fallback) "same universe, nearest by quality." - see
        # _closest_peers' own docstring.
        "peer_source": peer_source,
    }
