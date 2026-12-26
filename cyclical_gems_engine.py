"""
cyclical_gems_engine.py

TASK 116 (Director-directed, 26 Dec 2026) - "Cyclical gems": Step 0 (who
is cyclical), Step 1 (the six checks), Step 2 (ranking) and the colour
rule (item 5) for strong cyclical/commodity businesses near the bottom
of their cycle. Pure/engine-level - no Streamlit import, same split
convention as temp_setback_engine.py/industries_engine.py, so the
nightly scheduler job can run this with no UI dependency and every
function here is directly unit-testable.

Never edits top100_engine.py's own selection/scoring, and never edits
temporary_setback.py's own six checks - this is a SEPARATE pipeline
with its own, different checks and its own thresholds (cyclical_gems_
config.py), reusing read-only building blocks (industries_engine,
industry_store, commodities_engine/commodities_config, commodities_
store, industries_store, rising_stars_engine, temp_setback_engine.
price_rows_for, auto_compounder_engine's statement-reading primitives,
fundamentals_data, temporary_setback._as_of_bundle for the SAME no-
look-ahead publication-lag rule) wherever this codebase already
computes the exact same thing elsewhere.
"""
import datetime

import auto_compounder_engine as ace
import commodities_config as cc
import commodities_engine
import commodities_store
import cyclical_gems_config as cgc
import fundamentals_data
import industries_config as ic
import industries_engine as ie
import industries_store
import industry_store
import temp_setback_engine
import temporary_setback

try:
    import currency_risk_engine
except Exception:  # pragma: no cover - defensive only
    currency_risk_engine = None


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _today():
    return datetime.date.today()


# ======================================================================
# STEP 0 - who is cyclical (item 1). See cyclical_gems_config.py's own
# module docstring for the full reasoning behind every industry key and
# the high-exposure route below.
# ======================================================================

def industry_key_for_ticker(ticker, yahoo_industry=None):
    """The industries_config.py site-industry KEY for `ticker`
    (industries_engine.classify_industry(), reused verbatim - never a
    second classification scheme), or None. `yahoo_industry`: pass the
    already-looked-up Yahoo industry string to avoid a second industry_
    store read in a batch caller; omitted, this reads industry_store.
    get() itself."""
    name = yahoo_industry if yahoo_industry is not None else industry_store.get(ticker)
    return ie.classify_industry(ticker, name)


def build_high_exposure_tickers(log=print):
    """set(ticker, ...) rated "high" on EITHER side ("helps" or "hurts")
    of ANY commodity, via commodities_engine.resolve_exposure() - the
    combined NAMED_EXPOSURE + INDUSTRY_EXPOSURE layers TASK 105E already
    built (see cyclical_gems_config.py's own "Route B" docstring for why
    both sides are checked). One resolve_exposure() call per configured
    commodity - cheap enough to run once per Step 0 build; never calls
    Yahoo or the AI."""
    out = set()
    for commodity in cc.COMMODITIES:
        try:
            exposure = commodities_engine.resolve_exposure(commodity["key"])
        except Exception as e:
            log(f"[cyclical_gems] resolve_exposure({commodity['key']}) failed: {e}")
            continue
        for side in cgc.HIGH_EXPOSURE_SIDES:
            for entry in exposure.get(side) or []:
                if entry.get("level") == cgc.HIGH_EXPOSURE_LEVEL and entry.get("ticker"):
                    out.add(entry["ticker"])
    return out


def is_cyclical_ticker(ticker, yahoo_industry=None, high_exposure_tickers=None, log=print):
    """True if `ticker` is cyclical per Step 0 - industry route (Route A)
    OR high-exposure route (Route B). `high_exposure_tickers`: pass a
    pre-built set (build_high_exposure_tickers()) for a batch caller;
    omitted, this builds one itself (works, but expensive if called in
    a per-ticker loop - every real caller in this module passes the set)."""
    industry_key = industry_key_for_ticker(ticker, yahoo_industry=yahoo_industry)
    if industry_key in cgc.CYCLICAL_INDUSTRY_KEYS:
        return True
    if high_exposure_tickers is None:
        high_exposure_tickers = build_high_exposure_tickers(log=log)
    return ticker in high_exposure_tickers


def cyclical_universe(log=print):
    """{ticker: {"company_name", "industry_key"}} - every company in the
    SAME universe Rising Stars uses (rising_stars_engine.eligible_
    candidates() - item 1's own "same universe set and exclusions
    Rising Stars uses", reused rather than re-derived, same precedent
    this codebase already follows for that exact function - see that
    module's own docstring) whose industry is cyclical (Route A) OR
    rated high-exposure on some commodity (Route B)."""
    import rising_stars_engine

    candidates = rising_stars_engine.eligible_candidates(log=log)
    tickers = list(candidates.keys())
    industries_by_ticker = industry_store.get_many(tickers)
    high_exposure = build_high_exposure_tickers(log=log)

    out = {}
    for ticker, row in candidates.items():
        industry_key = industry_key_for_ticker(ticker, yahoo_industry=industries_by_ticker.get(ticker))
        if industry_key in cgc.CYCLICAL_INDUSTRY_KEYS or ticker in high_exposure:
            out[ticker] = {
                "company_name": (row.get("company_name") or row.get("name") or ticker) if isinstance(row, dict) else ticker,
                "industry_key": industry_key,
            }
    return out


# ----------------------------------------------------------------------
# Industry key -> "main commodity" (highest-level exposure), built once
# from commodities_config.INDUSTRY_EXPOSURE's own "helps" entries -
# never hand-maintained a second time (see cyclical_gems_config.py's
# own Step 0 docstring for the full worked-out mapping and reasoning).
# ----------------------------------------------------------------------
_LEVEL_RANK = {"high": 0, "medium": 1, "low": 2, None: 3}


def _build_industry_commodity_candidates():
    out = {}
    for commodity in cc.COMMODITIES:
        ckey = commodity["key"]
        for entry in cc.INDUSTRY_EXPOSURE.get(ckey) or []:
            if entry.get("direction") != "helps":
                continue
            industry_key = ic.YAHOO_NAME_TO_INDUSTRY.get(entry.get("industry"))
            # "shipping" (Marine Shipping) is excluded from this generic
            # scan even though commodities_config.INDUSTRY_EXPOSURE now
            # has its own "helps" default for dry_bulk_freight/
            # tanker_freight (added by this same task, for the
            # Commodities PAGE's own exposure display - item 8) - Marine
            # Shipping's own cycle-driver routing is handled specially,
            # by ticker (DRY_BULK_SHIPPING_TICKERS/TANKER_SHIPPING_
            # TICKERS below), never by a blanket per-industry default,
            # because the Director's own check 1 only gives dry bulk/
            # tanker owners a commodity index - every OTHER Marine
            # Shipping company (container lines, unclassified gas
            # carriers) must fall through to the industry-label route.
            if industry_key == "shipping":
                continue
            if industry_key in cgc.CYCLICAL_INDUSTRY_KEYS:
                out.setdefault(industry_key, []).append((ckey, entry.get("level")))
    # Fixed-ticker-only industries have no Yahoo industry NAME at all, so
    # the INDUSTRY_EXPOSURE name-keyed lookup above can never reach them -
    # hardcoded here (the obvious, unambiguous pairing for each), not a
    # guess: both commodities are this industry's own namesake product.
    out.setdefault("lithium_batteries", []).append(("lithium", "high"))
    out.setdefault("rare_earths_critical_minerals", []).append(("rare_earths", "high"))
    for key in out:
        out[key].sort(key=lambda pair: _LEVEL_RANK.get(pair[1], 3))
    return out


INDUSTRY_COMMODITY_CANDIDATES = _build_industry_commodity_candidates()

# Dry bulk / tanker shipping - the Director's own two named sub-drivers
# within "marine shipping" (item 1/check 1). industries_config.py has no
# dry-bulk-vs-tanker split of its own "Marine Shipping"/"shipping"
# industry - JUDGMENT CALL (flagged for Director review): this reuses
# industries_config.INDUSTRY_FIXED_TICKERS["shipping"]'s own already-
# confirmed tanker/gas-carrier tickers (STNG, DHT, INSW, TNK, FRO - real
# crude/product tanker owners; GASS/FLNG are LPG/LNG gas carriers, which
# are neither dry bulk nor tanker in the BDRY/BWET sense and are left on
# the industry-label route below) plus GOGL (Golden Ocean Group - a
# well-known dry bulk shipowner, the ONE dry-bulk-flavoured ticker on
# that same already-confirmed list) for the dry-bulk side. Deliberately
# NOT extended with other well-known dry bulk names (e.g. Star Bulk
# Carriers/SBLK) that this codebase's own static universe files don't
# actually confirm - same "only tickers confirmed against this site's
# own actual scanned universes, never a guess" discipline commodities_
# config.py's own module docstring holds itself to; GOGL alone is this
# task's own real, confirmed dry-bulk case, flagged as thin (one
# ticker) for Director review. Any OTHER Marine Shipping company
# (container lines, unclassified gas carriers) falls through to the
# industry-label ("bear phase") route, per the Director's own check-1
# catch-all for "container shipping... and any company without a
# commodity driver".
DRY_BULK_SHIPPING_TICKERS = frozenset({"GOGL"})
TANKER_SHIPPING_TICKERS = frozenset({"STNG", "DHT", "INSW", "TNK", "FRO"})


def main_commodity_for_ticker(ticker, industry_key):
    """The Director's "main commodity (highest-level exposure)" for a
    cyclical, commodity-linked ticker, or None when this ticker/industry
    has no single clean commodity driver (check 1 then falls to the
    industry-label "bear phase" route instead - the Director's own
    catch-all for oilfield services, chemicals, building materials,
    lumber, container shipping, trucking, rail, logistics and airlines,
    none of which have one obvious commodity price of their own).

    Dry bulk/tanker shipping is special-cased to the BDRY/BWET freight
    commodities (added by this same task, item 8) ahead of the general
    industry-key lookup, since "shipping"'s own general lookup (if any)
    would otherwise never point there."""
    if ticker in DRY_BULK_SHIPPING_TICKERS:
        return "dry_bulk_freight"
    if ticker in TANKER_SHIPPING_TICKERS:
        return "tanker_freight"
    candidates = INDUSTRY_COMMODITY_CANDIDATES.get(industry_key)
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0][0]
    # Several candidate commodities share this industry's own "helps"
    # default (e.g. diversified_miners defaults iron_ore/lithium/
    # rare_earths all to "high" - see cyclical_gems_config.py) - a
    # ticker's OWN NAMED_EXPOSURE level for a specific one of them
    # always wins over the shared industry default.
    best = None
    for rank_idx, (ckey, default_level) in enumerate(candidates):
        named = (cc.NAMED_EXPOSURE.get(ckey) or {}).get("helps") or []
        own_level = next((e["level"] for e in named if e.get("ticker") == ticker), None)
        level = own_level or default_level
        rank = (_LEVEL_RANK.get(level, 3), rank_idx)
        if best is None or rank < best[0]:
            best = (rank, ckey)
    return best[1] if best else candidates[0][0]


# ======================================================================
# STEP 1 - the six checks (item 2).
# ======================================================================

def _as_of_bundle(bundle, as_of_date):
    """Same no-look-ahead publication-lag truncation as Temporary
    setback (the Director's own "Same no-look-ahead publication-lag
    rules as Temporary setback" instruction) - reused verbatim from
    temporary_setback.py's own private helper (this codebase's own
    established "reuse, don't re-derive" precedent for a private-by-
    convention function, e.g. server.py's own api_v1._resolve_
    universe() call) rather than copy-pasting its truncation logic a
    second time, which could silently drift from Temporary setback's
    own rule over time."""
    return temporary_setback._as_of_bundle(bundle, as_of_date)


# -----------------------------------
# Check 1: near the cycle low.
# -----------------------------------

def price_fall_from_3y_high_pct(price_rows, as_of_date):
    """>=0 pct the latest close sits below the highest close/period-high
    in the rows - mirrors temporary_setback._check_price_fall()'s own
    `three_year_high = max(highs)` computation (that function's own
    docstring explains the two row shapes this also accepts: plain
    `(day_str, close)` rows, where the close doubles as its own high-
    water-mark candidate, or the nightly weekly-raw `(day_str, close,
    period_high)` rows) - but Cyclical gems only ever needs this single
    number, never Temporary setback's own more lenient 4-route OR/AND
    pass rule, so only the shared high-water-mark arithmetic is reused,
    not that function's own check semantics. `price_rows` is assumed
    already windowed to (at most) the 3 years up to `as_of_date` by the
    caller (temp_setback_engine.price_rows_for() - the SAME stored
    weekly-raw closes Temporary setback's own nightly job reads, never
    a second per-ticker Yahoo call)."""
    if not price_rows:
        return None
    closes = [r[1] for r in price_rows]
    highs = [r[2] if len(r) > 2 else r[1] for r in price_rows]
    latest_close = closes[-1]
    three_year_high = max(highs)
    if not three_year_high:
        return None
    return (1 - latest_close / three_year_high) * 100


def driver_state(ticker, industry_key, as_of_date=None, log=print):
    """{"kind": "commodity"|"industry"|"none", "key", "is_low",
    "range_position_pct", "label", "detail"} - the Director's own
    check 1 "cycle driver" rule:
      - commodity-linked: main_commodity_for_ticker()'s own pick - low
        when commodities_engine.price_stats(key)["range_position_pct"]
        <= cyclical_gems_config.DRIVER_RANGE_BOTTOM_PCT OR the
        commodity's OWN stored driver label is "headwind" (this
        codebase's existing driver_engine.LABELS vocabulary - see this
        module's own commit message/the task's handback report for why
        "headwind" is the Director's "bear phase" here: driver_engine's
        own tailwind/headwind framework already treats a headwind as
        price pressure HURTING producers, i.e. the commodity's price
        itself trending against them, the exact same direction as a
        "bear phase" for that commodity).
      - no commodity driver (oilfield services, chemicals, building
        materials, lumber, container shipping, trucking, rail, logistics,
        airlines, or any OTHER Marine Shipping company that isn't dry
        bulk/tanker): this ticker's OWN industry's current bull/bear
        label (industries_store.get_industry_result() + industries_
        engine.label_direction(), the fixed-rule, no-AI weekly line
        label industries_engine.py already computes - "bear" IS this
        codebase's own literal word for exactly what the Director calls
        a "bear phase" here, so no label-name mapping judgment call is
        needed on this route at all, unlike the commodity route above).
        Universe is resolved via industries_engine.classify_universe()
        with no "foreign US-listed" override (a simplification - this
        function has no independent signal for that flag; flagged for
        Director review, same as every other open judgment call)."""
    commodity_key = main_commodity_for_ticker(ticker, industry_key)
    if commodity_key:
        stats = commodities_engine.price_stats(commodity_key, now=None)
        label_state = commodities_store.get_label_state(commodity_key) or {}
        label = label_state.get("label")
        range_pos = stats.get("range_position_pct") if stats.get("available") else None
        is_low = (range_pos is not None and range_pos <= cgc.DRIVER_RANGE_BOTTOM_PCT) or label == "headwind"
        return {
            "kind": "commodity", "key": commodity_key, "is_low": bool(is_low),
            "range_position_pct": range_pos, "label": label,
            "detail": f"{commodity_key}: range position "
                      f"{f'{range_pos * 100:.0f}%' if range_pos is not None else 'n/a'}, label {label or 'unset'}",
        }

    try:
        universe = ie.classify_universe(ticker)
    except Exception as e:
        log(f"[cyclical_gems] classify_universe({ticker}) failed: {e}")
        universe = None
    result = industries_store.get_industry_result(industry_key, universe) if universe else None
    label = (result or {}).get("label")
    direction = ie.label_direction(label)
    return {
        "kind": "industry", "key": industry_key, "is_low": direction == "bear",
        "range_position_pct": None, "label": label,
        "detail": f"{industry_key}/{universe}: label {label or 'unset'}",
    }


def check_cycle_low(fall_pct, drv):
    ok_fall = fall_pct is not None and fall_pct >= cgc.PRICE_FALL_MIN_PCT
    ok_driver = bool((drv or {}).get("is_low"))
    return {
        "pass": bool(ok_fall and ok_driver),
        "fall_from_3y_high_pct": fall_pct,
        "driver": drv,
        "detail": (
            f"fall {fall_pct:.1f}% from 3y high (need >={cgc.PRICE_FALL_MIN_PCT:.0f}%), "
            f"driver {'low' if ok_driver else 'not low'} ({(drv or {}).get('detail', 'n/a')})"
        ) if fall_pct is not None else "no price data available",
    }


# -----------------------------------
# Check 2: low-cost producer.
# -----------------------------------

def _latest_operating_margin(income_df):
    oi = ace._latest(income_df, "operating_income")
    rev = ace._latest(income_df, "revenue")
    if oi is None or not rev:
        return None, oi
    return oi / rev, oi


def _peers_in_industry(industry_key, exclude_ticker=None, log=print):
    """Every OTHER ticker on the site in `industry_key` (industries_
    store's own ~148-industry TASK 107B scheme), unioned across every
    industries_store universe - the Director's "industry peers on the
    site", not "same-country peers only". Shared by peer_median_
    operating_margin()'s narrow-industry pass and its own widened-
    group pass (just called once per key in the group)."""
    peers = set()
    for universe in ic.UNIVERSES:
        try:
            for row in industries_store.get_membership(industry_key, universe):
                t = row.get("ticker")
                if t and t != exclude_ticker:
                    peers.add(t)
        except Exception as e:
            log(f"[cyclical_gems] get_membership({industry_key}, {universe}) failed: {e}")
    return peers


def _size_qualifying_peer_margins(peers, log=print):
    """{ticker: operating_margin} for every peer in `peers` that has
    BOTH a usable latest operating margin AND a market cap >=
    cgc.MARKET_VALUE_MIN_USD (the SAME >=US$1bn size rule check_size()
    already uses) - TASK 119 (Director-directed, urgent, 26 Dec 2026,
    item 5): a tiny, often loss-making junior/explorer sharing the same
    Yahoo industry bucket as a large, established producer has no
    business dragging that producer's own peer-median comparison down.
    Reads ONLY fundamentals_data.peek_cached_bundle() - a no-fetch,
    TTL-ignoring disk cache peek (same one temporary_setback.latest_
    known_period_end() already uses for exactly this "don't hammer
    Yahoo across hundreds of peers just to classify one ticker" reason)
    - never a live Yahoo call per peer. A peer with no cached bundle,
    no usable margin, or no usable market cap is simply excluded -
    never guessed."""
    out = {}
    for t in peers:
        try:
            bundle = fundamentals_data.peek_cached_bundle(t)
        except Exception:
            bundle = None
        if not bundle:
            continue
        income = bundle.get("income")
        if income is None or getattr(income, "empty", True):
            continue
        margin, _ = _latest_operating_margin(income)
        if margin is None:
            continue
        mcap = market_cap_usd(bundle, log=log)
        if mcap is None or mcap < cgc.MARKET_VALUE_MIN_USD:
            continue
        out[t] = margin
    return out


def _median(values):
    values = sorted(values)
    n = len(values)
    if n == 0:
        return None
    mid = n // 2
    return values[mid] if n % 2 else (values[mid - 1] + values[mid]) / 2


def peer_median_operating_margin(industry_key, exclude_ticker=None, log=print):
    """{"median": float|None, "peer_count": int, "peer_set_label": str,
    "widened": bool} - median LATEST operating margin across `industry_
    key`'s own SIZE-QUALIFYING peers only (>=US$1bn market cap, same
    rule check_size() uses - item 5's own fix: without this filter, a
    handful of tiny loss-making explorers/juniors sharing the same
    Yahoo industry bucket as a large established producer can drag the
    whole comparison down to a median the producer trivially beats).
    If the narrow industry has fewer than cgc.MIN_SIZE_QUALIFYING_PEERS
    size-qualifying peers, widens to every OTHER key in `industry_key`'s
    own named cyclical group (cgc.CYCLICAL_GROUPS - e.g. diversified_
    miners widens to the whole "metals & mining" group), still under
    the SAME size filter. "peer_set_label" names exactly which peer set
    was actually used, for the check's own transparent detail text.
    "median"/"peer_count" are 0/None when NOTHING qualifies even after
    widening - the existing "no industry peer median available on the
    site today" fallback (check_low_cost_producer()) is unchanged."""
    narrow_peers = _peers_in_industry(industry_key, exclude_ticker=exclude_ticker, log=log)
    margins_by_ticker = _size_qualifying_peer_margins(narrow_peers, log=log)

    if len(margins_by_ticker) >= cgc.MIN_SIZE_QUALIFYING_PEERS:
        return {
            "median": _median(margins_by_ticker.values()),
            "peer_count": len(margins_by_ticker),
            "peer_set_label": industry_key,
            "widened": False,
        }

    group_key = cgc.CYCLICAL_GROUP_BY_INDUSTRY_KEY.get(industry_key)
    if group_key is None:
        # Not one of the Director's named cyclical groups (shouldn't
        # happen for anything that reached check() at all, but never
        # guess at a group that doesn't exist) - use the narrow result,
        # even if it's thin.
        return {
            "median": _median(margins_by_ticker.values()),
            "peer_count": len(margins_by_ticker),
            "peer_set_label": industry_key,
            "widened": False,
        }

    widened_peers = set()
    for key in cgc.CYCLICAL_GROUPS[group_key]:
        if key == industry_key:
            widened_peers |= narrow_peers
        else:
            widened_peers |= _peers_in_industry(key, exclude_ticker=exclude_ticker, log=log)
    widened_margins = _size_qualifying_peer_margins(widened_peers, log=log)
    group_label = cgc.CYCLICAL_GROUP_LABELS[group_key]
    return {
        "median": _median(widened_margins.values()),
        "peer_count": len(widened_margins),
        "peer_set_label": (
            f"widened to {group_label} - fewer than {cgc.MIN_SIZE_QUALIFYING_PEERS} "
            f"qualifying {industry_key} peers"
        ),
        "widened": True,
    }


def check_low_cost_producer(as_of_bundle, peer_median_margin, peer_set_label=None, peer_count=None):
    """`peer_set_label`/`peer_count` (TASK 119, Director-directed,
    urgent, 26 Dec 2026, item 5, both optional): peer_median_
    operating_margin()'s own "peer_set_label"/"peer_count" - which
    peer set the median actually came from (the narrow industry_key,
    or "widened to <group> - ...") and how many peers it had, folded
    into "detail" so the admin/as-of output is transparent about it,
    e.g. "...vs industry peer median 7.4% (4 peers, diversified_
    miners)" or "...(9 peers, widened to metals & mining - fewer than
    5 qualifying diversified_miners peers)". Omitted (every caller
    that injects a raw `peer_median_margin` float directly without
    this context, e.g. a unit test), "detail" is worded exactly as
    before this parameter existed - byte-identical for that case."""
    income = as_of_bundle.get("income")
    if income is None or getattr(income, "empty", True):
        return {"pass": False, "detail": "income statement unavailable"}
    margin, oi = _latest_operating_margin(income)
    if margin is None:
        return {"pass": False, "detail": "operating margin unavailable"}
    if peer_median_margin is None:
        return {
            "pass": False, "latest_operating_margin_pct": margin * 100,
            "peer_median_operating_margin_pct": None,
            "detail": "no industry peer median available on the site today",
        }
    margin_pct = margin * 100
    peer_pct = peer_median_margin * 100
    profitable_enough = margin >= cgc.BREAK_EVEN_MARGIN_TOLERANCE_PCT / 100
    ok = margin >= peer_median_margin and profitable_enough
    detail = f"latest margin {margin_pct:.1f}% vs industry peer median {peer_pct:.1f}%"
    if peer_set_label:
        count_text = f"{peer_count} peers, " if peer_count is not None else ""
        detail += f" ({count_text}{peer_set_label})"
    return {
        "pass": bool(ok),
        "latest_operating_margin_pct": margin_pct,
        "peer_median_operating_margin_pct": peer_pct,
        "operating_income": oi,
        "detail": detail,
    }


# -----------------------------------
# Check 3: strong balance sheet.
# -----------------------------------

def check_strong_balance_sheet(as_of_bundle):
    income = as_of_bundle.get("income")
    balance = as_of_bundle.get("balance")
    if income is None or balance is None or getattr(income, "empty", True) or getattr(balance, "empty", True):
        return {"pass": False, "detail": "income statement or balance sheet unavailable"}

    oi_by_year = ace.series_by_date(income, "operating_income")
    da_by_year = ace.series_by_date(income, "reconciled_depreciation")
    years = sorted(oi_by_year.keys(), reverse=True)[:cgc.BALANCE_SHEET_EBITDA_LOOKBACK_YEARS]
    ebitdas = [
        oi_by_year[y] + da_by_year[y] for y in years
        if oi_by_year.get(y) is not None and da_by_year.get(y) is not None
    ]
    avg_ebitda = (sum(ebitdas) / len(ebitdas)) if ebitdas else None

    total_debt = ace._latest(balance, "total_debt")
    cash = ace._latest(balance, "cash")
    net_debt = (total_debt - cash) if (total_debt is not None and cash is not None) else None

    if net_debt is not None and net_debt <= 0:
        leverage_ok, net_debt_to_avg_ebitda = True, None
    elif net_debt is not None and avg_ebitda is not None and avg_ebitda > 0:
        net_debt_to_avg_ebitda = net_debt / avg_ebitda
        leverage_ok = net_debt_to_avg_ebitda < cgc.NET_DEBT_TO_5Y_AVG_EBITDA_MAX
    else:
        net_debt_to_avg_ebitda = None
        leverage_ok = False

    oi_latest = ace._latest(income, "operating_income")
    interest_expense = ace._latest(income, "interest_expense")
    if not interest_expense:
        coverage_ok, interest_cover = True, None
    elif oi_latest is not None:
        interest_cover = oi_latest / abs(interest_expense)
        coverage_ok = interest_cover >= cgc.INTEREST_COVER_MIN
    else:
        interest_cover = None
        coverage_ok = False

    return {
        "pass": bool(leverage_ok and coverage_ok),
        "net_debt": net_debt, "avg_ebitda_5y": avg_ebitda,
        "net_debt_to_5y_avg_ebitda": net_debt_to_avg_ebitda,
        "interest_cover": interest_cover,
        "detail": (
            ("net cash" if net_debt is not None and net_debt <= 0 else
             f"net debt/5y avg EBITDA {net_debt_to_avg_ebitda:.1f}x" if net_debt_to_avg_ebitda is not None else
             "leverage unavailable")
            + ", " +
            ("no interest expense" if not interest_expense else
             f"interest cover {interest_cover:.1f}x" if interest_cover is not None else "coverage unavailable")
        ),
    }


# -----------------------------------
# Check 4: cash across the cycle.
# -----------------------------------

def _fcf_by_year(cashflow_df):
    """Same approach as temporary_setback.py's own private _per_year_
    fcf() (free_cash_flow row if present, else operating_cash_flow -
    abs(capex)) - NOT imported from there (this module must stay
    independent of temporary_setback.py's own internals per this task's
    "never touch/import Temporary setback's own check logic" rule), but
    built from the exact same auto_compounder_engine building blocks so
    the two pipelines can never disagree about what "free cash flow for
    fiscal year Y" means."""
    fcf = ace.series_by_date(cashflow_df, "free_cash_flow")
    if fcf:
        return fcf
    ocf = ace.series_by_date(cashflow_df, "operating_cash_flow")
    capex = ace.series_by_date(cashflow_df, "capex")
    return {
        d: ocf[d] - abs(capex[d]) for d in ocf
        if d in capex and ocf[d] is not None and capex[d] is not None
    }


def _roc_by_year(as_of_bundle):
    """{date: return_on_capital} - NOPAT/average-invested-capital, the
    SAME formula and building blocks auto_compounder_engine._build_
    cost_of_capital()'s own private _roic_for() closure already uses
    (reused here as separate calls to its own public/reusable pieces,
    since that closure itself isn't a standalone importable function) -
    ROE (net income / equity) substituted for a financials-mode ticker,
    same precedent as that closure's own TASK 34 ROE-for-ROIC rule."""
    income = as_of_bundle.get("income")
    balance = as_of_bundle.get("balance")
    if income is None or balance is None:
        return {}
    info = as_of_bundle.get("info") or {}
    is_financials = ace._ac_is_financials(info)
    equity_by_year = ace.series_by_date(balance, "stockholders_equity")
    debt_by_year = ace.series_by_date(balance, "total_debt")
    cash_by_year = ace.series_by_date(balance, "cash")
    years_desc = sorted(equity_by_year.keys(), reverse=True)
    if is_financials:
        net_income_by_year = ace.series_by_date(income, "net_income")
        return {
            y: net_income_by_year[y] / equity_by_year[y]
            for y in years_desc
            if equity_by_year.get(y) and net_income_by_year.get(y) is not None
        }
    pretax_by_year = ace.series_by_date(income, "pretax_income")
    tax_by_year = ace.series_by_date(income, "tax_provision")
    op_income_by_year = ace.series_by_date(income, "operating_income")
    out = {}
    for y in years_desc:
        op_inc = op_income_by_year.get(y)
        if op_inc is None:
            continue
        tax_ttm = ace.effective_tax_rate(tax_by_year.get(y), pretax_by_year.get(y))
        nopat = op_inc * (1 - tax_ttm)
        invested_capital = ace._avg_invested_capital_for_year(
            equity_by_year, debt_by_year, cash_by_year, years_desc, y)
        if invested_capital:
            out[y] = nopat / invested_capital
    return out


def check_cash_across_cycle(as_of_bundle):
    cashflow = as_of_bundle.get("cashflow")
    if cashflow is None or getattr(cashflow, "empty", True):
        return {"pass": False, "detail": "cash flow statement unavailable"}
    fcf_by_year = _fcf_by_year(cashflow)
    last5_dates = sorted(fcf_by_year.keys(), reverse=True)[:cgc.FCF_LOOKBACK_YEARS]
    fcf_vals = [fcf_by_year[d] for d in last5_dates]
    fcf_positive_count = sum(1 for v in fcf_vals if v is not None and v > 0)
    fcf_ok = len(last5_dates) >= cgc.FCF_POSITIVE_YEARS_MIN and fcf_positive_count >= cgc.FCF_POSITIVE_YEARS_MIN

    roc_by_year = _roc_by_year(as_of_bundle)
    roc_dates = sorted(roc_by_year.keys(), reverse=True)[:cgc.ROC_LOOKBACK_YEARS]
    roc_vals = [roc_by_year[d] for d in roc_dates]
    avg_roc = (sum(roc_vals) / len(roc_vals)) if roc_vals else None
    roc_ok = avg_roc is not None and avg_roc * 100 >= cgc.AVG_RETURN_ON_CAPITAL_MIN_PCT

    return {
        "pass": bool(fcf_ok and roc_ok),
        "fcf_positive_count": fcf_positive_count, "fcf_years_on_file": len(last5_dates),
        "avg_return_on_capital_pct": (avg_roc * 100) if avg_roc is not None else None,
        "detail": (
            f"FCF positive in {fcf_positive_count} of {len(last5_dates)} fiscal year(s) on file "
            f"(need >={cgc.FCF_POSITIVE_YEARS_MIN} of {cgc.FCF_LOOKBACK_YEARS}), "
            f"{cgc.ROC_LOOKBACK_YEARS}y avg return on capital "
            f"{f'{avg_roc * 100:.1f}%' if avg_roc is not None else 'n/a'} "
            f"(need >={cgc.AVG_RETURN_ON_CAPITAL_MIN_PCT:.0f}%)"
        ),
    }


# -----------------------------------
# Check 5: size.
# -----------------------------------

def market_cap_usd(bundle, log=print):
    basics = ace._basics(bundle)
    mcap, currency = basics.get("market_cap"), basics.get("currency")
    if mcap is None:
        return None
    if not currency or currency == "USD":
        return mcap
    if currency_risk_engine is None:
        return None
    try:
        fx = currency_risk_engine.get_fx_history(currency, "USD")
        closes = (fx or {}).get("closes") or []
        return mcap * closes[-1] if closes else None
    except Exception as e:
        log(f"[cyclical_gems] market_cap_usd FX conversion ({currency}->USD) failed: {e}")
        return None


def check_size(market_cap_usd_value):
    ok = market_cap_usd_value is not None and market_cap_usd_value >= cgc.MARKET_VALUE_MIN_USD
    return {
        "pass": bool(ok),
        "market_cap_usd": market_cap_usd_value,
        "detail": (
            f"market value US${market_cap_usd_value / 1e9:.2f}bn (need >=US$"
            f"{cgc.MARKET_VALUE_MIN_USD / 1e9:.0f}bn)"
        ) if market_cap_usd_value is not None else "market value unavailable",
    }


# -----------------------------------
# Check 6: high operating leverage.
# -----------------------------------

def check_operating_leverage(as_of_bundle):
    income = as_of_bundle.get("income")
    if income is None or getattr(income, "empty", True):
        return {"pass": None, "measurable": False, "detail": "income statement unavailable"}
    revenue_by_year = ace.series_by_date(income, "revenue")
    oi_by_year = ace.series_by_date(income, "operating_income")
    years = sorted(revenue_by_year.keys(), reverse=True)[:cgc.OPERATING_LEVERAGE_LOOKBACK_YEARS]
    usable = [y for y in years if revenue_by_year.get(y) is not None and oi_by_year.get(y) is not None]
    if len(usable) < 2:
        return {"pass": None, "measurable": False, "detail": "fewer than 2 usable fiscal years on file"}

    margins = [oi_by_year[y] / revenue_by_year[y] for y in usable if revenue_by_year[y]]
    avg_margin = (sum(margins) / len(margins)) if margins else None

    low_year = min(usable, key=lambda y: revenue_by_year[y])
    high_year = max(usable, key=lambda y: revenue_by_year[y])
    if low_year == high_year or low_year >= high_year:
        # No real upswing in the window (lowest-revenue year must come
        # BEFORE the highest-revenue year, per the Director's own "lowest
        # before highest" rule) - "not measurable", a neutral, not a fail.
        return {
            "pass": None, "measurable": False,
            "detail": "no upswing (lowest-revenue year is not before the highest-revenue year "
                      "in the last 5 fiscal years on file)",
        }

    rev_delta = revenue_by_year[high_year] - revenue_by_year[low_year]
    oi_delta = oi_by_year[high_year] - oi_by_year[low_year]
    if not rev_delta:
        return {"pass": None, "measurable": False, "detail": "no revenue change between the two years"}

    incremental_margin = oi_delta / rev_delta
    ok = (
        avg_margin is not None and incremental_margin * 100 >= cgc.INCREMENTAL_MARGIN_MIN_PCT
        and avg_margin > 0 and incremental_margin >= cgc.INCREMENTAL_MARGIN_MULTIPLE_OF_AVG_MIN * avg_margin
    )
    return {
        "pass": bool(ok), "measurable": True,
        "incremental_operating_margin_pct": incremental_margin * 100,
        "avg_operating_margin_pct": (avg_margin * 100) if avg_margin is not None else None,
        "low_revenue_year": low_year.isoformat(), "high_revenue_year": high_year.isoformat(),
        "detail": (
            f"incremental margin {incremental_margin * 100:.1f}% between {low_year.isoformat()} "
            f"(low revenue) and {high_year.isoformat()} (high revenue) vs "
            f"{cgc.OPERATING_LEVERAGE_LOOKBACK_YEARS}y avg margin "
            f"{f'{avg_margin * 100:.1f}%' if avg_margin is not None else 'n/a'} "
            f"(need >={cgc.INCREMENTAL_MARGIN_MIN_PCT:.0f}% AND "
            f">={cgc.INCREMENTAL_MARGIN_MULTIPLE_OF_AVG_MIN}x the average)"
        ),
    }


# ----------------------------------------------------------------------
# Combined Step 1 entry point.
# ----------------------------------------------------------------------

def admin_price_rows(ticker, as_of_date, log=print):
    """Price rows for the admin "as of" test (item 9), which can be
    asked about a date years in the past (the Director's own BHP.AX
    2016-02-15 test case) - temp_setback_engine.price_rows_for()'s own
    stored weekly-raw closes only cover a ROLLING ~5-year window from
    TODAY, so a sufficiently old as_of needs a real historical fetch
    instead. Tries the stored rows first (covers every "as of today/
    recently" case, e.g. the VALE-today test case, with no live call at
    all); falls back to temporary_setback._yahoo_daily_closes() - reused
    here purely for its PRICE-FETCHING role (a plain "daily closes up to
    as_of_date" call), never its own check semantics - when the stored
    rows don't reach back far enough to cover the 3-year lookback this
    check needs as of that date."""
    stored = (temp_setback_engine.price_rows_for([ticker]) or {}).get(ticker)
    need_start = (as_of_date - datetime.timedelta(days=365 * 3)).isoformat()
    if stored:
        dates = [r[0].isoformat() if hasattr(r[0], "isoformat") else str(r[0]) for r in stored]
        in_window = [r for r, d in zip(stored, dates) if d <= as_of_date.isoformat()]
        if in_window and min(dates) <= need_start:
            return in_window
    try:
        rows = temporary_setback._yahoo_daily_closes(ticker, as_of_date, log=log)
    except Exception as e:
        log(f"[cyclical_gems] admin_price_rows({ticker}) Yahoo fallback failed: {e}")
        rows = []
    return rows or None


def check(ticker, industry_key, as_of=None, log=print, price_rows=None,
          bundle=None, peer_median_margin=None):
    """Runs all six Cyclical gems checks for `ticker` as of `as_of`
    (defaults to today). `bundle`/`price_rows`/`peer_median_margin` are
    all OPTIONAL injection points (used by the admin as-of test and unit
    tests) - omitted, this fetches them itself (fundamentals_data.
    get_bundle(), temp_setback_engine.price_rows_for(), peer_median_
    operating_margin()).

    Returns {"ticker", "as_of", "overall": "pass"|"fail", "checks": {...},
    "operating_leverage_neutral": bool, "no_statements_as_of": bool} -
    checks 1-5 ("cycle_low", "low_cost_producer", "strong_balance_
    sheet", "cash_across_cycle", "size") ALL must pass; check 6
    ("operating_leverage") is excluded from the pass/fail gate when
    "not measurable" (pass is None) - the Director's own "not
    measurable (not a fail; counts as neutral in ranking)" rule - but
    still recorded for Step 2's own ranking score.

    "no_statements_as_of" (TASK 119, Director-directed, urgent, 26 Dec
    2026): True when there are ZERO as-of-eligible fiscal years on
    file at all for `as_of_date` (as opposed to some data existing but
    the company genuinely failing "low_cost_producer"/"strong_balance_
    sheet"/"cash_across_cycle" on its merits) - the admin "as of" test
    panel reads this to show "no financial statements on file for this
    date" instead of a plain fail for those three checks. Never
    changes "overall" or any individual check's own "pass" value -
    same read-only-signal convention as temporary_setback.check()'s
    own identically-named field (reused verbatim: _eligible_fy_count()
    is that module's own helper, not duplicated here)."""
    as_of_date = as_of or _today()
    if isinstance(as_of_date, datetime.datetime):
        as_of_date = as_of_date.date()

    if bundle is None:
        bundle = fundamentals_data.get_bundle(ticker) or {}
    as_of_bundle = _as_of_bundle(bundle, as_of_date)
    eligible_years = temporary_setback._eligible_fy_count(as_of_bundle)

    if price_rows is None:
        price_rows = (temp_setback_engine.price_rows_for([ticker]) or {}).get(ticker)
    fall_pct = price_fall_from_3y_high_pct(price_rows, as_of_date)
    drv = driver_state(ticker, industry_key, as_of_date=as_of_date, log=log)

    peer_set_label, peer_count = None, None
    if peer_median_margin is None:
        peer_result = peer_median_operating_margin(industry_key, exclude_ticker=ticker, log=log)
        peer_median_margin = peer_result["median"]
        peer_set_label = peer_result["peer_set_label"]
        peer_count = peer_result["peer_count"]

    mcap_usd = market_cap_usd(bundle, log=log)

    checks = {
        "cycle_low": check_cycle_low(fall_pct, drv),
        "low_cost_producer": check_low_cost_producer(
            as_of_bundle, peer_median_margin, peer_set_label=peer_set_label, peer_count=peer_count),
        "strong_balance_sheet": check_strong_balance_sheet(as_of_bundle),
        "cash_across_cycle": check_cash_across_cycle(as_of_bundle),
        "size": check_size(mcap_usd),
        "operating_leverage": check_operating_leverage(as_of_bundle),
    }
    hard_checks = [c for c in cgc.CHECK_ORDER if c != "operating_leverage"]
    overall = "pass" if all(checks[c]["pass"] for c in hard_checks) else "fail"

    return {
        "ticker": ticker, "as_of": as_of_date.isoformat(), "industry_key": industry_key,
        "overall": overall, "checks": checks,
        "operating_leverage_neutral": checks["operating_leverage"]["pass"] is None,
        "no_statements_as_of": eligible_years == 0,
    }


def first_failed_check(result):
    """The Director's item 7 "first failed check" - CHECK_ORDER order,
    operating_leverage excluded (it's never a hard fail - see check()'s
    own docstring) - or None if every hard check passed."""
    checks = result.get("checks") or {}
    for name in cgc.CHECK_ORDER:
        if name == "operating_leverage":
            continue
        if not (checks.get(name) or {}).get("pass"):
            return name
    return None


# ======================================================================
# STEP 2 - ranking (item 3): top 20 by depth of fall, how low the driver
# is in its range, margin vs peer median, balance sheet strength and
# operating leverage.
# ======================================================================

def rank_score(result):
    """Higher = better/more compelling. Equal-weighted sum of five
    normalised (roughly 0-1) components - a DRAFT, documented scoring
    rule (the Director's spec names the five inputs but not a formula or
    their relative weights), flagged for Director review same as every
    other draft decision in this codebase. A missing component
    contributes 0 (never guessed, never excludes the candidate from
    ranking outright - it already passed every hard check to be here at
    all)."""
    checks = result.get("checks") or {}
    cycle_low = checks.get("cycle_low") or {}
    low_cost = checks.get("low_cost_producer") or {}
    balance = checks.get("strong_balance_sheet") or {}
    leverage = checks.get("operating_leverage") or {}

    fall_component = min((cycle_low.get("fall_from_3y_high_pct") or 0) / 100, 1.0)
    range_pos = (cycle_low.get("driver") or {}).get("range_position_pct")
    driver_component = (1 - min(range_pos, 1.0)) if range_pos is not None else 0.5

    margin = low_cost.get("latest_operating_margin_pct")
    peer = low_cost.get("peer_median_operating_margin_pct")
    margin_component = min(max((margin - peer) / 20.0, 0.0), 1.0) if margin is not None and peer is not None else 0.0

    net_debt_to_ebitda = balance.get("net_debt_to_5y_avg_ebitda")
    if balance.get("net_debt") is not None and balance.get("net_debt") <= 0:
        balance_component = 1.0
    elif net_debt_to_ebitda is not None:
        balance_component = min(max(1 - net_debt_to_ebitda / cgc.NET_DEBT_TO_5Y_AVG_EBITDA_MAX, 0.0), 1.0)
    else:
        balance_component = 0.0

    inc_margin = leverage.get("incremental_operating_margin_pct")
    leverage_component = min(max((inc_margin or 0) / 100, 0.0), 1.0) if leverage.get("measurable") else 0.3

    return fall_component + driver_component + margin_component + balance_component + leverage_component


def rank_passers(results):
    """[result, ...] sorted by rank_score() descending, truncated to
    cyclical_gems_config.RANK_TOP_N (item 3's own "top 20 go to Step
    3"). `results`: check()'s own output for every ticker whose
    `overall` is "pass" - a non-passer must never be passed in here."""
    passers = [r for r in results if r.get("overall") == "pass"]
    passers.sort(key=rank_score, reverse=True)
    return passers[: cgc.RANK_TOP_N]


# ======================================================================
# Colours (item 5) - computed by CODE, never by the AI.
# ======================================================================

def compute_colour(result, ai_verdict=None, ai_confidence=None):
    """The Director's own exact colour rule (item 5):
      GREEN "Big opportunity": driver in bottom 25% of range (or deep
        bear phase), passes checks 2 and 3, verdict cyclical with
        confidence high/medium.
      LIGHT GREEN "Opportunity": driver in bottom 40%, verdict cyclical.
      AMBER "Watch": verdict unclear or low confidence.
      RED "Probably structural": verdict structural.
    Returns one of cyclical_gems_config.COLOR_* or None (no AI verdict
    yet - "Watch"/pending, the caller decides how to render that; this
    function never invents a verdict). "deep bear phase" (commodity
    route, no numeric range) is treated as equivalent to bottom-25% for
    the GREEN threshold - a DRAFT reading, flagged for Director review:
    there's no numeric "how deep" figure for the label-only (industry or
    commodity-headwind-with-no-range-data) case, so a bear/headwind
    label alone, with no numeric range position at all, is treated as
    "deep" rather than merely "low" by this function."""
    if ai_verdict == cgc.VERDICT_STRUCTURAL:
        return cgc.COLOR_RED
    if ai_verdict == cgc.VERDICT_UNCLEAR or ai_confidence == cgc.CONFIDENCE_LOW:
        return cgc.COLOR_AMBER
    if ai_verdict != cgc.VERDICT_CYCLICAL:
        return None

    checks = result.get("checks") or {}
    drv = (checks.get("cycle_low") or {}).get("driver") or {}
    range_pos = drv.get("range_position_pct")
    deep = range_pos is None and drv.get("is_low")  # label-only route, no numeric range at all
    bottom_25 = (range_pos is not None and range_pos <= cgc.GREEN_DRIVER_RANGE_PCT) or deep
    bottom_40 = (range_pos is not None and range_pos <= cgc.DRIVER_RANGE_BOTTOM_PCT) or drv.get("is_low")

    checks2_3_pass = bool((checks.get("low_cost_producer") or {}).get("pass")) and \
        bool((checks.get("strong_balance_sheet") or {}).get("pass"))
    confidence_ok = ai_confidence in (cgc.CONFIDENCE_HIGH, cgc.CONFIDENCE_MEDIUM)

    if bottom_25 and checks2_3_pass and confidence_ok:
        return cgc.COLOR_GREEN
    if bottom_40:
        return cgc.COLOR_LIGHT_GREEN
    return cgc.COLOR_AMBER


def sort_key(entry):
    """Sort order for the tab (item 5's own "Sort green -> light green
    -> amber -> red, biggest fall first")."""
    colour = entry.get("colour")
    fall = (((entry.get("result") or {}).get("checks") or {}).get("cycle_low") or {}).get("fall_from_3y_high_pct") or 0
    return (cgc.COLOR_SORT_ORDER.get(colour, 9), -fall)


# ======================================================================
# Item 7 - Top 200 card-line reason for a cyclical company NOT on the
# Cyclical gems tab (first failed check, or "not in today's top 20").
# ======================================================================

# ======================================================================
# Nightly job - Step 0 + Step 1 + Step 2, "daily, after Rising Stars"
# (item 2). Capped like Rising Stars at 60 live Yahoo fallback calls a
# night (item 2's own "any live Yahoo fallback capped like Rising
# Stars at 60/night").
# ======================================================================
NIGHTLY_YAHOO_FALLBACK_CAP = 60


def run_step1_nightly(now=None, log=print):
    """Builds Step 0 (cyclical_universe()), runs the six checks for
    every ticker in it (price rows from temp_setback_engine.
    price_rows_for() - the SAME stored weekly-raw closes Temporary
    setback's own nightly job reads, never a second per-ticker Yahoo
    call for a ticker that already has stored closes), ranks the
    passers (rank_passers()), and saves every result via cyclical_
    gems_store - colour is saved as None here (item 5's colour rule
    needs an AI verdict, which Step 3 fills in separately, same split
    as every other AI-gated colour/label on this site).

    Returns {"assessed", "checked", "passed", "ranked", "yahoo_fallback_calls"}.

    TASK 119: only ever called from the real nightly job (always
    `now=None` or a real datetime - no admin "as of" path reaches this
    function, that's cyclical_gems_engine.check()/admin_price_rows()
    below), but `now` is normalized the same defensive way as every
    other function this task touched, in case that ever changes."""
    import cyclical_gems_store as store

    now = now or _now()
    as_of = now.date() if hasattr(now, "date") else now
    universe = cyclical_universe(log=log)
    store.save_universe(universe)
    tickers = list(universe.keys())
    store.prune_checks_not_in(tickers)
    if not tickers:
        log("[cyclical_gems] Step 1: nothing in the cyclical universe tonight")
        return {"assessed": 0, "checked": 0, "passed": 0, "ranked": 0, "yahoo_fallback_calls": 0}

    price_rows_by_ticker = temp_setback_engine.price_rows_for(tickers)
    yahoo_calls = 0
    results = []
    for ticker in tickers:
        price_rows = price_rows_by_ticker.get(ticker)
        if price_rows is None and yahoo_calls >= NIGHTLY_YAHOO_FALLBACK_CAP:
            continue
        try:
            result = check(ticker, universe[ticker]["industry_key"], as_of=as_of, log=log, price_rows=price_rows)
        except Exception as e:
            log(f"[cyclical_gems] {ticker}: Step 1 check failed: {e}")
            continue
        if price_rows is None:
            yahoo_calls += 1
        results.append(result)

    top20 = {r["ticker"] for r in rank_passers(results)}
    for result in results:
        score = rank_score(result) if result.get("overall") == "pass" else None
        store.save_check_result(
            result["ticker"], result, rank_score=score,
            in_top20=result["ticker"] in top20, colour=None, now=(now or _now()).isoformat(),
        )
    passed = sum(1 for r in results if r.get("overall") == "pass")
    log(f"[cyclical_gems] Step 1: {len(results)}/{len(tickers)} checked, {passed} passed, "
        f"{len(top20)} ranked into today's top 20, {yahoo_calls} Yahoo fallback call(s)")
    return {"assessed": len(tickers), "checked": len(results), "passed": passed,
            "ranked": len(top20), "yahoo_fallback_calls": yahoo_calls}


def card_line_reason(result, in_top20):
    """The Director's own item 7 wording: the first failed hard check's
    short reason, or "not in today's top 20" when every hard check
    passed but this ticker didn't make Step 2's own top 20 cut today."""
    if result is None:
        return None
    failed = first_failed_check(result)
    if failed is not None:
        return cgc.CARD_LINE_FAIL_REASON[failed]
    if not in_top20:
        return cgc.CARD_LINE_NOT_IN_TOP20_REASON
    return None
