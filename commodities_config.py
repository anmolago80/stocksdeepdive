"""
commodities_config.py - static configuration for the Commodities tab
(TASK 105, 18 Dec 2026, extended by TASK 105E, Director-directed,
24 Dec 2026): every commodity's Yahoo futures ticker (or a listed-fund
proxy, or a proxy-with-currency-converted-fallback), display unit,
AI news-search words, and the "who a higher price helps / hurts"
exposure lists, grouped under 7 overview headings.

DRAFT exposure lists and proxy tickers: started from the Director's
own mock (commodities_mock.html) and extended with well-known,
distinctly-exposed companies already in this site's own universes.
This is data, not logic - safe to correct without touching any other
module. TASK 105's own report proposes these to the Director for
review before INCREMENTAL_MARGIN_LIVE-style owner-only switches are
ever turned on for the public. Nothing here is invented: every
"hurts"/"helps" slot left empty below is left empty BECAUSE no company
this site covers has a confident, direct exposure - never filled with
a guess.

COMMODITIES[i]["yahoo_ticker"] is None exactly when a direct Yahoo
futures contract doesn't exist for that commodity; "proxy_ticker" is
then a listed FUND (one that tracks the commodity itself or a basket
of its producers - e.g. lithium's LIT) or a physically-backed trust
(uranium's SRUUF, TASK 105E) used as a stand-in, shown on the page
labelled "Proxy: <proxy_name>" per the Director's spec. A single
company's own share price is NEVER used as a commodity-price proxy
(Director fix, 19 Dec 2026, TASK 105 item 3: the original draft
wrongly used FMG.AX/Fortescue and WHC.AX/Whitehaven Coal as iron ore's
and thermal coal's own "price" - a company's share price reflects far
more than one commodity and is not that commodity's price). iron_ore
and thermal_coal have a configured yahoo_ticker (TIO=F, MTF=F) and NO
proxy at all - if that futures ticker has no good data on Railway, the
commodity simply shows "Price not available" rather than falling back
to any company's shares; the AI commentary may still run for it,
discussing drivers from headlines without any price figure (see
commodities_engine.build_refresh_context()'s own docstring). Every
ticker here - futures and proxy alike - is verified LIVE against
Yahoo by the Admin Dashboard's own "Check prices" test (see app.py's
Commodities admin panel), never assumed correct from this file alone.

TASK 105E (Director-directed, 24 Dec 2026): two new OPTIONAL per-
commodity fields, "fallback_ticker" and "fallback_currency" (both
absent/None on every commodity that doesn't need one). When the
primary ticker/proxy_ticker returns no usable history,
commodities_engine.fetch_commodity_prices() retries against
fallback_ticker; if fallback_currency is set (non-"USD"), every
fetched close is converted to USD via currency_risk_engine.
historical_fx_rate(fallback_currency, "USD", <that row's own date>) -
per-date accurate, never a single flat "today's rate" applied across
a whole historical series. Currently used only by uranium (SRUUF
primary, US-UN.TO CAD-denominated fallback) - a generic, reusable
mechanism, not a uranium-only special case.
"""

GROUPS = [
    ("precious", "Precious metals"),
    ("industrial_metals", "Industrial metals"),
    ("energy", "Energy"),
    ("battery_nuclear", "Battery and nuclear"),
    ("grains", "Grains"),
    ("softs", "Softs"),
    ("livestock_dairy", "Livestock and dairy"),
    # TASK 116 (Director-directed, 26 Dec 2026, item 8): two freight-rate
    # cards for Cyclical gems' own dry-bulk/tanker-shipping cycle-driver
    # checks - a NEW group, not folded into an existing one (freight
    # rates are indices/ETF proxies, not a physical commodity price, so
    # they don't belong under "industrial_metals"/"energy" etc).
    ("freight", "Freight"),
]
GROUP_LABELS = dict(GROUPS)

COMMODITIES = [
    {
        "key": "gold", "name": "Gold", "group": "precious",
        "unit": "US$ per ounce", "yahoo_ticker": "GC=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["gold price", "gold bullion", "central bank gold reserves"],
    },
    {
        "key": "silver", "name": "Silver", "group": "precious",
        "unit": "US$ per ounce", "yahoo_ticker": "SI=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["silver price", "silver bullion", "silver industrial demand"],
    },
    {
        # TASK 105E (Director-directed, 24 Dec 2026, "no commodity is
        # discarded" rework): restored. Major global PGM producers
        # (Anglo American Platinum, Sibanye-Stillwater, Impala
        # Platinum) are JSE-listed, outside this site's covered
        # universes - but Sibanye-Stillwater's own NYSE ADR (SBSW) IS
        # a genuine, directly-listed US ticker, used in NAMED_EXPOSURE.
        "key": "platinum", "name": "Platinum", "group": "precious",
        "unit": "US$ per ounce", "yahoo_ticker": "PL=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["platinum price", "platinum mine supply South Africa", "catalytic converter demand"],
    },
    {
        "key": "palladium", "name": "Palladium", "group": "precious",
        "unit": "US$ per ounce", "yahoo_ticker": "PA=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["palladium price", "palladium autocatalyst demand", "Russia palladium supply"],
    },
    {
        "key": "copper", "name": "Copper", "group": "industrial_metals",
        "unit": "US$ per pound", "yahoo_ticker": "HG=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["copper price", "copper mine supply", "copper demand grid"],
    },
    {
        "key": "iron_ore", "name": "Iron ore", "group": "industrial_metals",
        "unit": "US$ per tonne, 62% Fe", "yahoo_ticker": "TIO=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["iron ore price", "iron ore China steel demand", "iron ore port stocks"],
    },
    {
        "key": "aluminium", "name": "Aluminium", "group": "industrial_metals",
        "unit": "US$ per tonne", "yahoo_ticker": "ALI=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["aluminium price", "aluminium smelter output", "alumina supply"],
    },
    {
        # TASK 105E (Director-directed, 24 Dec 2026): survives the drop
        # rule - confident producers Nucor/Steel Dynamics are both
        # long-standing S&P 500 constituents.
        "key": "steel_hrc", "name": "US hot-rolled steel", "group": "industrial_metals",
        "unit": "US$ per short ton", "yahoo_ticker": "HRC=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["hot-rolled steel price", "US steel tariffs", "steel mill capacity utilization"],
    },
    {
        "key": "brent_oil", "name": "Brent oil", "group": "energy",
        "unit": "US$ per barrel", "yahoo_ticker": "BZ=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["Brent crude oil price", "OPEC supply", "oil demand forecast"],
    },
    {
        "key": "natural_gas", "name": "Natural gas", "group": "energy",
        "unit": "US$ per MMBtu", "yahoo_ticker": "NG=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["natural gas price", "LNG export", "gas storage inventory"],
    },
    {
        "key": "thermal_coal", "name": "Thermal coal", "group": "energy",
        "unit": "US$ per tonne", "yahoo_ticker": "MTF=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["thermal coal price", "Newcastle coal", "coal power demand"],
    },
    {
        # TASK 105E (Director-directed, 24 Dec 2026): a confident second
        # US E&P WTI ticker survives the drop rule (ConocoPhillips/Devon
        # Energy helps; Delta Air Lines hurts via jet fuel - a DIFFERENT
        # airline than brent_oil's own Qantas, to avoid double-citing).
        "key": "wti_oil", "name": "WTI oil", "group": "energy",
        "unit": "US$ per barrel", "yahoo_ticker": "CL=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["WTI crude oil price", "US shale production", "EIA inventory report"],
    },
    {
        # TASK 105E: a REFINED product - a higher price generally HELPS
        # a refiner's own crack spread (the opposite of crude oil's own
        # helps/hurts direction, where a refiner is the BUYER of the
        # feedstock, not the seller of the refined product).
        "key": "gasoline", "name": "Gasoline", "group": "energy",
        "unit": "US cents per gallon", "yahoo_ticker": "RB=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["RBOB gasoline price", "US refinery utilization", "gasoline demand driving season"],
    },
    {
        "key": "heating_oil", "name": "Diesel/heating oil", "group": "energy",
        "unit": "US cents per gallon", "yahoo_ticker": "HO=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["diesel price", "heating oil price", "distillate inventory"],
    },
    {
        # TASK 105E (Director-directed, 24 Dec 2026): Sprott Physical
        # Uranium Trust - replaces the old URA (Global X Uranium ETF)
        # proxy entirely. SRUUF (US-OTC, US$) is tried first; U-UN.TO
        # (TSX, CAD) is the fallback if SRUUF has no usable data, with
        # every fetched close converted to USD via the generic
        # fallback_ticker/fallback_currency mechanism (see this
        # module's own docstring). NAMED_EXPOSURE/STARTING_NOTES unchanged.
        "key": "uranium", "name": "Uranium", "group": "battery_nuclear",
        "unit": "US$ per pound", "yahoo_ticker": None,
        "proxy_ticker": "SRUUF", "proxy_name": "Sprott Physical Uranium Trust",
        "fallback_ticker": "U-UN.TO", "fallback_currency": "CAD",
        "search_words": ["uranium price", "uranium reactor restart", "nuclear fuel contract"],
    },
    {
        "key": "lithium", "name": "Lithium", "group": "battery_nuclear",
        "unit": "US$ per tonne, carbonate", "yahoo_ticker": None,
        "proxy_ticker": "LIT", "proxy_name": "Global X Lithium & Battery Tech ETF",
        "search_words": ["lithium price", "lithium carbonate", "battery grade lithium supply"],
    },
    {
        # TASK 105E (Director-directed, 24 Dec 2026): rare earths/
        # critical minerals - fits battery_nuclear (EV-magnet/battery
        # supply chain), same as uranium/lithium above. Proxy only, no
        # direct Yahoo futures contract exists.
        "key": "rare_earths", "name": "Rare earths", "group": "battery_nuclear",
        "unit": "US$ per kg", "yahoo_ticker": None,
        "proxy_ticker": "REMX", "proxy_name": "VanEck Rare Earth/Strategic Metals ETF",
        "search_words": ["rare earth price", "NdPr oxide", "rare earth export controls"],
    },
    {
        "key": "wheat", "name": "Wheat", "group": "grains",
        "unit": "US cents per bushel", "yahoo_ticker": "ZW=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["wheat price", "wheat harvest", "Black Sea grain export"],
    },
    {
        "key": "corn", "name": "Corn", "group": "grains",
        "unit": "US cents per bushel", "yahoo_ticker": "ZC=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["corn price", "US corn harvest", "corn ethanol demand"],
    },
    {
        "key": "soybeans", "name": "Soybeans", "group": "grains",
        "unit": "US cents per bushel", "yahoo_ticker": "ZS=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["soybean price", "China soybean imports", "US soybean harvest"],
    },
    {
        "key": "soybean_oil", "name": "Soybean oil", "group": "grains",
        "unit": "US cents per pound", "yahoo_ticker": "ZL=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["soybean oil price", "biodiesel demand soybean oil", "vegetable oil supply"],
    },
    {
        "key": "soybean_meal", "name": "Soybean meal", "group": "grains",
        "unit": "US$ per short ton", "yahoo_ticker": "ZM=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["soybean meal price", "livestock feed demand", "soybean crush margin"],
    },
    {
        # TASK 105E (Director-directed, 24 Dec 2026): restored.
        "key": "oats", "name": "Oats", "group": "grains",
        "unit": "US cents per bushel", "yahoo_ticker": "ZO=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["oats price", "oat crop Canada", "oat milk demand"],
    },
    {
        "key": "rice", "name": "Rice", "group": "grains",
        "unit": "US$ per hundredweight", "yahoo_ticker": "ZR=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["rice price", "US rice harvest", "Asia rice export demand"],
    },
    {
        "key": "coffee", "name": "Coffee", "group": "softs",
        "unit": "US cents per pound", "yahoo_ticker": "KC=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["coffee price", "coffee crop Brazil Vietnam", "arabica robusta supply"],
    },
    {
        "key": "cocoa", "name": "Cocoa", "group": "softs",
        "unit": "US$ per metric ton", "yahoo_ticker": "CC=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["cocoa price", "West Africa cocoa crop", "chocolate demand cocoa shortage"],
    },
    {
        # TASK 105E (Director-directed, 24 Dec 2026): restored.
        "key": "sugar", "name": "Sugar", "group": "softs",
        "unit": "US cents per pound", "yahoo_ticker": "SB=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["sugar price", "Brazil sugar cane crop", "sugar ethanol diversion"],
    },
    {
        "key": "cotton", "name": "Cotton", "group": "softs",
        "unit": "US cents per pound", "yahoo_ticker": "CT=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["cotton price", "US cotton harvest", "cotton textile demand China"],
    },
    {
        "key": "orange_juice", "name": "Orange juice", "group": "softs",
        "unit": "US cents per pound", "yahoo_ticker": "OJ=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["orange juice price", "Florida citrus greening", "Brazil orange crop"],
    },
    {
        "key": "lumber", "name": "Lumber", "group": "softs",
        "unit": "US$ per 1,000 board feet", "yahoo_ticker": "LBR=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["lumber price", "US homebuilding starts", "sawmill curtailment"],
    },
    {
        "key": "live_cattle", "name": "Live cattle", "group": "livestock_dairy",
        "unit": "US cents per pound", "yahoo_ticker": "LE=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["live cattle price", "US cattle herd size", "beef demand"],
    },
    {
        "key": "feeder_cattle", "name": "Feeder cattle", "group": "livestock_dairy",
        "unit": "US cents per pound", "yahoo_ticker": "GF=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["feeder cattle price", "cattle feedlot placements", "corn feed cost cattle"],
    },
    {
        "key": "lean_hogs", "name": "Lean hogs", "group": "livestock_dairy",
        "unit": "US cents per pound", "yahoo_ticker": "HE=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["lean hogs price", "US hog herd", "pork export demand"],
    },
    {
        # TASK 105E (Director-directed, 24 Dec 2026): restored.
        "key": "milk_class_iii", "name": "Milk (Class III)", "group": "livestock_dairy",
        "unit": "US$ per hundredweight", "yahoo_ticker": "DC=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["Class III milk price", "US milk production", "cheese demand dairy"],
    },
    {
        # TASK 116 (Director-directed, 26 Dec 2026, item 8): Cyclical
        # gems' own "cycle driver" for dry bulk shipping companies (see
        # cyclical_gems_engine.py's own driver_state()). No direct Yahoo
        # dry-bulk-freight futures contract is tracked here - BDRY (the
        # Breakwave Dry Bulk Shipping ETF) is used as the live, tradeable
        # proxy, per this module's own "proxy_ticker" convention for a
        # commodity with no direct futures ticker (same pattern as
        # lithium's LIT). yahoo_ticker is left None (not BDRY itself) so
        # fetch_commodity_prices()'s own proxy-ticker branch (not the
        # primary futures branch) is what actually runs, consistent with
        # every other proxy-only commodity in this file.
        "key": "dry_bulk_freight", "name": "Dry bulk freight", "group": "freight",
        "unit": "US$ (BDRY ETF price)", "yahoo_ticker": None,
        "proxy_ticker": "BDRY", "proxy_name": "Breakwave Dry Bulk Shipping ETF",
        "search_words": ["dry bulk freight rates", "Baltic Dry Index", "China iron ore shipping demand"],
    },
    {
        # TASK 116 (Director-directed, 26 Dec 2026, item 8): Cyclical
        # gems' own "cycle driver" for tanker shipping companies. BWET
        # (the Breakwave Tanker Shipping ETF) is the proxy, same
        # reasoning as dry_bulk_freight above.
        "key": "tanker_freight", "name": "Tanker freight", "group": "freight",
        "unit": "US$ (BWET ETF price)", "yahoo_ticker": None,
        "proxy_ticker": "BWET", "proxy_name": "Breakwave Tanker Shipping ETF",
        "search_words": ["tanker freight rates", "crude oil tanker demand", "product tanker rates"],
    },
]
COMMODITIES_BY_KEY = {c["key"]: c for c in COMMODITIES}

# Every KEPT ticker above is, to the best of this task's own knowledge,
# a genuine, currently-listed, actively-traded CME/CBOT/ICE futures
# contract or ETF - but a LIVE "does this ticker actually have a price
# within the last 10 days" check could not be run from this development
# environment (its network policy blocks every Yahoo Finance host
# outright). Per this module's own docstring, "every ticker here... is
# verified LIVE against Yahoo by the Admin Dashboard's own 'Check
# prices' test... never assumed correct from this file alone" - the
# owner's own first post-deploy "Check prices" run is this task's real
# verification step, exactly like every ticker already in this file.

# ======================================================================
# "Who a higher price helps / hurts" - TASK 105E rework (Director-
# directed, 24 Dec 2026): "every commodity is linked to every company
# in our scanned universes that it materially affects", via TWO
# combined layers (see commodities_engine.resolve_exposure() for how
# they're merged at render time):
#
#   NAMED_EXPOSURE: specific, researched companies, each with its own
#   level and ONE factual reason sentence reflecting THAT COMPANY's
#   real business mix. A named entry OVERRIDES the industry layer for
#   the same ticker+commodity (it is never duplicated).
#
#   INDUSTRY_EXPOSURE: a mapping from each commodity to the Yahoo
#   industry name(s) (industry_store's own raw Yahoo .info["industry"]
#   string, the SAME taxonomy nightly_scan.py's per-ticker fetch
#   already captures) it affects, each with a direction/level/reason.
#   At render time, EVERY scanned company (scan_store.all_scanned_
#   companies()) whose industry_store entry matches one of these names
#   is picked up automatically - zero per-company hand-curation, and
#   coverage grows for free as industry_store fills in over time and
#   more universes get scanned.
#
# Level rubric (every entry below judges itself against this, not just
# copied from an example without thinking it through):
#   "high"   = the commodity is the company's main product, or its
#              single biggest cost (roughly >30% of revenue or cost).
#   "medium" = a significant product or cost (roughly 10-30%).
#   "low"    = a real but minor link (<10%).
# NAMED_EXPOSURE entries judge the COMPANY's own actual business mix;
# INDUSTRY_EXPOSURE entries judge what's TYPICAL for a company in that
# industry (a default, refined per-company by any matching named entry).
#
# Only tickers confirmed against this site's own actual scanned
# universes (scanner_engine.py's AUSTRALIA_UNIVERSES/USA_UNIVERSES,
# FTSE 100/250, TSX 60/Composite, Nikkei 225, TOPIX 500, Oslo All
# Share, DAX/CAC 40/AEX/SMI/OMX Stockholm 30) are used below - never a
# guess; an entry the Director's own draft named but this file could
# not confirm (e.g. a plausible-looking but unverifiable ticker) was
# either replaced with a confirmed equivalent or left out, named
# explicitly in this task's own commit message.
#
# NOTE on coffee (carried over from TASK 105): Starbucks/Nestle are
# coffee BUYERS (roasters/retailers), correctly placed under "hurts",
# not "helps".
# ======================================================================

NAMED_EXPOSURE = {
    "gold": {
        "helps": [
            {"ticker": "NST.AX", "name": "Northern Star Resources", "level": "high",
             "reason": "A pure-play Australian gold producer; profit moves directly with the gold price."},
            {"ticker": "EVN.AX", "name": "Evolution Mining", "level": "high",
             "reason": "A multi-mine Australian gold (and copper) producer."},
            {"ticker": "NEM", "name": "Newmont", "level": "high",
             "reason": "The world's largest listed gold miner by production."},
        ],
        "hurts": [],
    },
    "silver": {
        "helps": [
            {"ticker": "FRES.L", "name": "Fresnillo", "level": "high",
             "reason": "The world's largest primary silver producer."},
            {"ticker": "PAAS", "name": "Pan American Silver", "level": "high",
             "reason": "A major silver (and gold) miner across the Americas."},
        ],
        "hurts": [],
    },
    "platinum": {
        "helps": [
            {"ticker": "SBSW", "name": "Sibanye-Stillwater", "level": "high",
             "reason": "A major platinum group metals producer with US (Montana) and South African mines - directly NYSE-listed."},
        ],
        "hurts": [
            {"ticker": "F", "name": "Ford Motor", "level": "low",
             "reason": "Platinum is used in catalytic converters, a minor input cost relative to total vehicle cost."},
            {"ticker": "GM", "name": "General Motors", "level": "low",
             "reason": "Platinum is used in catalytic converters, a minor input cost relative to total vehicle cost."},
        ],
    },
    "palladium": {
        "helps": [
            {"ticker": "SBSW", "name": "Sibanye-Stillwater", "level": "high",
             "reason": "A major platinum group metals producer with US (Montana) and South African mines - directly NYSE-listed."},
        ],
        "hurts": [
            {"ticker": "F", "name": "Ford Motor", "level": "low",
             "reason": "Palladium is used in catalytic converters, a minor input cost relative to total vehicle cost."},
            {"ticker": "GM", "name": "General Motors", "level": "low",
             "reason": "Palladium is used in catalytic converters, a minor input cost relative to total vehicle cost."},
        ],
    },
    "copper": {
        "helps": [
            {"ticker": "SFR.AX", "name": "Sandfire Resources", "level": "high",
             "reason": "Nearly pure copper, so profit moves the most."},
            {"ticker": "FCX", "name": "Freeport-McMoRan", "level": "high",
             "reason": "A large producer with US and Indonesian mines."},
            {"ticker": "BHP.AX", "name": "BHP", "level": "medium",
             "reason": "Copper is a growing share, but iron ore still matters."},
        ],
        "hurts": [
            {"ticker": "RWC.AX", "name": "Reliance Worldwide", "level": "medium",
             "reason": "Copper is a key input for plumbing fittings."},
            {"ticker": "CARR", "name": "Carrier Global", "level": "low",
             "reason": "Uses copper in heating and cooling equipment, one of many material inputs."},
        ],
    },
    "iron_ore": {
        "helps": [
            {"ticker": "RIO.AX", "name": "Rio Tinto", "level": "high",
             "reason": "The Pilbara's largest iron ore producer by volume."},
            {"ticker": "FMG.AX", "name": "Fortescue", "level": "high",
             "reason": "A near-pure-play Pilbara iron ore exporter."},
            {"ticker": "VALE", "name": "Vale", "level": "high",
             "reason": "The world's largest iron ore producer."},
        ],
        "hurts": [
            {"ticker": "BSL.AX", "name": "BlueScope Steel", "level": "high",
             "reason": "Iron ore (and scrap) is a major raw-material cost for steelmaking."},
        ],
    },
    "aluminium": {
        "helps": [
            {"ticker": "S32.AX", "name": "South32", "level": "medium",
             "reason": "A major alumina and aluminium producer among several commodities it mines."},
            {"ticker": "AA", "name": "Alcoa", "level": "high",
             "reason": "One of the world's largest aluminium producers."},
        ],
        "hurts": [
            {"ticker": "ORA.AX", "name": "Orora", "level": "medium",
             "reason": "Aluminium is a direct input cost for beverage can packaging."},
        ],
    },
    "steel_hrc": {
        "helps": [
            {"ticker": "NUE", "name": "Nucor", "level": "high",
             "reason": "The largest US steel producer by volume; profit moves directly with the steel price."},
            {"ticker": "STLD", "name": "Steel Dynamics", "level": "high",
             "reason": "A major US steel producer and recycler."},
        ],
        "hurts": [
            {"ticker": "BSL.AX", "name": "BlueScope Steel", "level": "medium",
             "reason": "BlueScope both makes and buys steel inputs; a higher US benchmark price raises its own feedstock cost where it is a buyer, not a producer."},
            {"ticker": "DHI", "name": "D.R. Horton", "level": "medium",
             "reason": "Structural steel and rebar are a direct input cost for a homebuilder."},
            {"ticker": "LEN", "name": "Lennar", "level": "medium",
             "reason": "Structural steel and rebar are a direct input cost for a homebuilder."},
        ],
    },
    "brent_oil": {
        "helps": [
            {"ticker": "WDS.AX", "name": "Woodside Energy", "level": "high",
             "reason": "An Australian oil and LNG producer."},
            {"ticker": "SHEL.L", "name": "Shell", "level": "high",
             "reason": "A major integrated oil and gas producer."},
            {"ticker": "EQNR.OL", "name": "Equinor", "level": "high",
             "reason": "A major North Sea oil and gas producer."},
        ],
        "hurts": [
            {"ticker": "QAN.AX", "name": "Qantas", "level": "high",
             "reason": "Jet fuel is one of an airline's largest operating costs."},
        ],
    },
    "natural_gas": {
        "helps": [
            {"ticker": "STO.AX", "name": "Santos", "level": "high",
             "reason": "A major Australian gas (and oil) producer."},
            {"ticker": "EQT", "name": "EQT Corp", "level": "high",
             "reason": "The largest US natural gas producer."},
        ],
        "hurts": [
            {"ticker": "IPL.AX", "name": "Incitec Pivot", "level": "high",
             "reason": "Natural gas is the main feedstock cost for its fertiliser plants."},
        ],
    },
    "thermal_coal": {
        "helps": [
            {"ticker": "WHC.AX", "name": "Whitehaven Coal", "level": "high",
             "reason": "A major Australian thermal coal exporter."},
            {"ticker": "YAL.AX", "name": "Yancoal Australia", "level": "high",
             "reason": "A major Australian coal producer."},
        ],
        "hurts": [],
    },
    "wti_oil": {
        "helps": [
            {"ticker": "COP", "name": "ConocoPhillips", "level": "high",
             "reason": "A major US oil and gas exploration and production company."},
            {"ticker": "DVN", "name": "Devon Energy", "level": "high",
             "reason": "A major US shale oil producer."},
        ],
        "hurts": [
            {"ticker": "DAL", "name": "Delta Air Lines", "level": "high",
             "reason": "Jet fuel, derived from crude oil, is one of an airline's largest operating costs."},
        ],
    },
    "gasoline": {
        "helps": [
            {"ticker": "VLO", "name": "Valero Energy", "level": "high",
             "reason": "One of the largest US refiners; a higher gasoline price widens its own refining margin."},
            {"ticker": "MPC", "name": "Marathon Petroleum", "level": "high",
             "reason": "A major US refiner; sells gasoline as a refined product, not a feedstock buyer of it."},
        ],
        "hurts": [],
    },
    "heating_oil": {
        "helps": [
            {"ticker": "PSX", "name": "Phillips 66", "level": "high",
             "reason": "A major US refiner producing diesel and heating oil; a higher price widens its own refining margin."},
            {"ticker": "MPC", "name": "Marathon Petroleum", "level": "high",
             "reason": "A major US refiner selling diesel and heating oil as refined products."},
        ],
        "hurts": [],
    },
    "uranium": {
        "helps": [
            {"ticker": "PDN.AX", "name": "Paladin Energy", "level": "high",
             "reason": "A uranium producer restarting Namibian production."},
            {"ticker": "CCJ", "name": "Cameco", "level": "high",
             "reason": "One of the world's largest listed uranium producers."},
        ],
        "hurts": [],
    },
    "lithium": {
        "helps": [
            {"ticker": "PLS.AX", "name": "Pilbara Minerals", "level": "high",
             "reason": "A pure-play Australian lithium (spodumene) producer."},
            {"ticker": "ALB", "name": "Albemarle", "level": "high",
             "reason": "One of the world's largest lithium producers."},
        ],
        "hurts": [],
    },
    "rare_earths": {
        "helps": [
            {"ticker": "MP", "name": "MP Materials", "level": "high",
             "reason": "The largest rare earth producer in the Western Hemisphere."},
            {"ticker": "LYC.AX", "name": "Lynas Rare Earths", "level": "high",
             "reason": "The largest rare earth producer outside China."},
        ],
        "hurts": [],
    },
    "wheat": {
        "helps": [
            {"ticker": "GNC.AX", "name": "GrainCorp", "level": "medium",
             "reason": "A grain handler and exporter whose trading margins benefit from active, well-priced markets."},
            {"ticker": "NTR", "name": "Nutrien", "level": "low",
             "reason": "An agricultural inputs retailer; higher wheat prices support farmer spending on inputs - an indirect link."},
        ],
        "hurts": [],
    },
    "corn": {
        "helps": [
            {"ticker": "ADM", "name": "Archer-Daniels-Midland", "level": "medium",
             "reason": "A major global grain trader and processor whose trading margins benefit from active, well-priced markets."},
            {"ticker": "BG", "name": "Bunge Global", "level": "medium",
             "reason": "A major global grain trader and processor."},
        ],
        "hurts": [
            {"ticker": "TSN", "name": "Tyson Foods", "level": "medium",
             "reason": "Corn is a major, direct input cost for livestock feed."},
        ],
    },
    "soybeans": {
        "helps": [
            {"ticker": "ADM", "name": "Archer-Daniels-Midland", "level": "medium",
             "reason": "A major global soybean trader and processor."},
            {"ticker": "BG", "name": "Bunge Global", "level": "medium",
             "reason": "A major global soybean trader and processor."},
        ],
        "hurts": [
            {"ticker": "TSN", "name": "Tyson Foods", "level": "medium",
             "reason": "Soybean meal (crushed from soybeans) is a major, direct input cost for livestock feed."},
        ],
    },
    "soybean_oil": {
        "helps": [
            {"ticker": "ADM", "name": "Archer-Daniels-Midland", "level": "medium",
             "reason": "A major global soybean crusher selling soybean oil as a refined product."},
            {"ticker": "BG", "name": "Bunge Global", "level": "medium",
             "reason": "A major global soybean crusher selling soybean oil as a refined product."},
        ],
        "hurts": [],
    },
    "soybean_meal": {
        "helps": [
            {"ticker": "ADM", "name": "Archer-Daniels-Midland", "level": "medium",
             "reason": "A major global soybean crusher selling soybean meal as a refined product."},
            {"ticker": "BG", "name": "Bunge Global", "level": "medium",
             "reason": "A major global soybean crusher selling soybean meal as a refined product."},
        ],
        "hurts": [
            {"ticker": "TSN", "name": "Tyson Foods", "level": "medium",
             "reason": "Soybean meal is a major, direct input cost for livestock feed."},
        ],
    },
    "oats": {
        "helps": [
            {"ticker": "GNC.AX", "name": "GrainCorp", "level": "low",
             "reason": "A grain handler whose trading margins include oats among several grains - a weaker link than its wheat trading."},
        ],
        "hurts": [
            {"ticker": "PEP", "name": "PepsiCo", "level": "medium",
             "reason": "Owns Quaker Oats; oats are a direct input cost for its cereal and snack lines."},
            {"ticker": "GIS", "name": "General Mills", "level": "medium",
             "reason": "Oats are a direct input cost for its cereal lines (e.g. Cheerios)."},
            {"ticker": "POST", "name": "Post Holdings", "level": "medium",
             "reason": "Oats are a direct input cost for its cereal lines."},
        ],
    },
    "rice": {
        "helps": [
            {"ticker": "SGLLV.AX", "name": "SunRice (Ricegrowers)", "level": "high",
             "reason": "Australia's major rice grower/processor/exporter - the Director's own flagged candidate; confidence in this exact ticker is moderate, not full, and should be re-confirmed by the owner's own Admin Dashboard check."},
        ],
        "hurts": [
            {"ticker": "CMG", "name": "Chipotle Mexican Grill", "level": "low",
             "reason": "Rice is a menu ingredient, a minor share of total food cost."},
        ],
    },
    "sugar": {
        "helps": [
            {"ticker": "CSAN", "name": "Cosan", "level": "high",
             "reason": "A major Brazilian sugar and ethanol producer, directly NYSE-listed; confidence in current index/universe membership is moderate, not full."},
        ],
        "hurts": [
            {"ticker": "KO", "name": "Coca-Cola", "level": "medium",
             "reason": "Sugar is a direct input cost for its beverage lines."},
            {"ticker": "PEP", "name": "PepsiCo", "level": "medium",
             "reason": "Sugar is a direct input cost for its beverage and snack lines."},
            {"ticker": "MDLZ", "name": "Mondelez International", "level": "medium",
             "reason": "Sugar is a direct input cost for its confectionery lines."},
            {"ticker": "HSY", "name": "The Hershey Company", "level": "medium",
             "reason": "Sugar is a direct input cost for its confectionery lines."},
        ],
    },
    "cotton": {
        "helps": [],
        "hurts": [
            {"ticker": "RL", "name": "Ralph Lauren", "level": "medium",
             "reason": "Cotton is a direct input cost for apparel manufacturing."},
            {"ticker": "LEVI", "name": "Levi Strauss & Co.", "level": "high",
             "reason": "Denim is cotton-intensive; cotton is a direct, major input cost."},
            {"ticker": "PVH", "name": "PVH Corp", "level": "medium",
             "reason": "Cotton is a direct input cost across its apparel brands."},
            {"ticker": "GIL", "name": "Gildan Activewear", "level": "high",
             "reason": "A basic-apparel manufacturer where cotton is one of the largest single input costs."},
            {"ticker": "HBI", "name": "Hanesbrands", "level": "high",
             "reason": "A basic-apparel manufacturer where cotton is one of the largest single input costs."},
        ],
    },
    "orange_juice": {
        "helps": [],
        "hurts": [
            {"ticker": "KO", "name": "Coca-Cola", "level": "low",
             "reason": "Owns Minute Maid/Simply; oranges are a direct but small input cost relative to total beverage portfolio."},
        ],
    },
    "cocoa": {
        "helps": [],
        "hurts": [
            {"ticker": "HSY", "name": "The Hershey Company", "level": "high",
             "reason": "Cocoa is a direct, major input cost for a chocolate maker."},
            {"ticker": "MDLZ", "name": "Mondelez International", "level": "medium",
             "reason": "Cocoa is a direct input cost for its confectionery lines among a broader snack portfolio."},
        ],
    },
    "lumber": {
        "helps": [
            {"ticker": "WY", "name": "Weyerhaeuser", "level": "high",
             "reason": "One of the largest private timber and lumber producers in North America."},
        ],
        "hurts": [
            {"ticker": "DHI", "name": "D.R. Horton", "level": "medium",
             "reason": "Lumber is a major, direct input cost for a homebuilder."},
            {"ticker": "LEN", "name": "Lennar", "level": "medium",
             "reason": "Lumber is a major, direct input cost for a homebuilder."},
        ],
    },
    "live_cattle": {
        "helps": [],
        "hurts": [
            {"ticker": "TSN", "name": "Tyson Foods", "level": "high",
             "reason": "Live cattle are the single biggest direct input cost for its beef segment."},
        ],
    },
    "feeder_cattle": {
        "helps": [],
        "hurts": [
            {"ticker": "TSN", "name": "Tyson Foods", "level": "high",
             "reason": "Feeder cattle are a direct input cost for its beef segment's own cattle supply chain."},
        ],
    },
    "lean_hogs": {
        "helps": [],
        "hurts": [
            {"ticker": "TSN", "name": "Tyson Foods", "level": "high",
             "reason": "Live hogs are the single biggest direct input cost for its pork segment."},
        ],
    },
    "milk_class_iii": {
        "helps": [
            {"ticker": "SAP.TO", "name": "Saputo", "level": "medium",
             "reason": "A major Canadian dairy processor; milk is a direct input, but a cooperative-sourced one that doesn't move 1:1 with the US Class III benchmark."},
        ],
        "hurts": [
            {"ticker": "DPZ", "name": "Domino's Pizza", "level": "high",
             "reason": "Cheese is one of the single largest direct input costs for a pizza chain."},
            {"ticker": "PZZA", "name": "Papa John's International", "level": "high",
             "reason": "Cheese is one of the single largest direct input costs for a pizza chain."},
            {"ticker": "KHC", "name": "Kraft Heinz", "level": "medium",
             "reason": "Milk/dairy is a direct input cost for its cheese and dairy lines among a broader food portfolio."},
        ],
    },
    "coffee": {
        "helps": [],
        "hurts": [
            {"ticker": "SBUX", "name": "Starbucks", "level": "high",
             "reason": "Coffee beans are a direct, major input cost for a coffee retailer."},
            {"ticker": "NESN.SW", "name": "Nestle", "level": "medium",
             "reason": "A major coffee roaster (Nescafe/Nespresso); coffee beans are a direct input cost among a much broader consumer-goods portfolio."},
        ],
    },
    # TASK 116 (Director-directed, 26 Dec 2026, item 8): freight-rate
    # named exposure. Tickers are industries_config.INDUSTRY_FIXED_
    # TICKERS["shipping"]'s own already-confirmed tanker/gas-carrier
    # supplement (STNG/DHT/INSW/TNK/FRO - real crude/product tanker
    # owners) plus GOGL (Golden Ocean Group, also on that same list) for
    # dry bulk - see cyclical_gems_engine.py's own DRY_BULK_SHIPPING_
    # TICKERS/TANKER_SHIPPING_TICKERS docstring for why no other dry
    # bulk/tanker names are added (this file's own "only tickers
    # confirmed against this site's own actual scanned universes"
    # discipline - GASS/FLNG are gas carriers, neither dry bulk nor
    # tanker, so they have no "helps" entry under either freight key).
    "dry_bulk_freight": {
        "helps": [
            {"ticker": "GOGL", "name": "Golden Ocean Group", "level": "high",
             "reason": "A pure-play dry bulk shipowner; dry bulk freight rates are its direct revenue driver."},
        ],
        "hurts": [],
    },
    "tanker_freight": {
        "helps": [
            {"ticker": "STNG", "name": "Scorpio Tankers", "level": "high",
             "reason": "A pure-play product tanker owner; tanker freight rates are its direct revenue driver."},
            {"ticker": "DHT", "name": "DHT Holdings", "level": "high",
             "reason": "A pure-play crude tanker owner; tanker freight rates are its direct revenue driver."},
            {"ticker": "INSW", "name": "International Seaways", "level": "high",
             "reason": "A pure-play crude/product tanker owner; tanker freight rates are its direct revenue driver."},
            {"ticker": "TNK", "name": "Teekay Tankers", "level": "high",
             "reason": "A pure-play product tanker owner; tanker freight rates are its direct revenue driver."},
            {"ticker": "FRO", "name": "Frontline", "level": "high",
             "reason": "A pure-play crude tanker owner; tanker freight rates are its direct revenue driver."},
        ],
        "hurts": [],
    },
}

# INDUSTRY_EXPOSURE: the industry layer (see NAMED_EXPOSURE's own
# leading comment above for the full rule). Industry names are Yahoo's
# own .info["industry"] taxonomy strings (the same ones industry_store
# caches) - every scanned company whose industry_store entry matches
# one of these is picked up automatically by commodities_engine.
# resolve_exposure(), with the level/direction/reason below as the
# DEFAULT for a typical company in that industry (a NAMED_EXPOSURE
# entry for that same ticker+commodity always overrides this default).
INDUSTRY_EXPOSURE = {
    "gold": [{"industry": "Gold", "direction": "helps", "level": "high",
              "reason": "Gold is this industry's own product; profit moves directly with the gold price."}],
    "silver": [{"industry": "Silver", "direction": "helps", "level": "high",
                "reason": "Silver is this industry's own product; profit moves directly with the silver price."}],
    "platinum": [{"industry": "Other Precious Metals & Mining", "direction": "helps", "level": "high",
                  "reason": "Platinum group metals are this industry's own product."}],
    "palladium": [{"industry": "Other Precious Metals & Mining", "direction": "helps", "level": "high",
                   "reason": "Platinum group metals are this industry's own product."}],
    "copper": [
        {"industry": "Copper", "direction": "helps", "level": "high",
         "reason": "Copper is this industry's own product; profit moves directly with the copper price."},
        {"industry": "Building Products & Equipment", "direction": "hurts", "level": "medium",
         "reason": "Copper piping and wiring are a direct input cost for building products."},
        {"industry": "Auto Parts", "direction": "hurts", "level": "low",
         "reason": "Copper wiring is a minor input cost among many vehicle materials."},
    ],
    "iron_ore": [
        {"industry": "Other Industrial Metals & Mining", "direction": "helps", "level": "high",
         "reason": "A diversified-miner default for iron ore producers without a dedicated 'Iron Ore' industry tag."},
        {"industry": "Steel", "direction": "hurts", "level": "high",
         "reason": "Iron ore is the single biggest raw-material cost for steelmaking."},
    ],
    "aluminium": [
        {"industry": "Aluminum", "direction": "helps", "level": "high",
         "reason": "Aluminium is this industry's own product; profit moves directly with the aluminium price."},
        {"industry": "Packaging & Containers", "direction": "hurts", "level": "medium",
         "reason": "Aluminium is a direct input cost for cans and other metal packaging."},
        {"industry": "Auto Parts", "direction": "hurts", "level": "low",
         "reason": "Aluminium is a minor input cost among many vehicle materials."},
    ],
    "steel_hrc": [
        {"industry": "Steel", "direction": "helps", "level": "high",
         "reason": "Steel is this industry's own product; profit moves directly with the steel price."},
        {"industry": "Auto Manufacturers", "direction": "hurts", "level": "medium",
         "reason": "Steel is a direct body/chassis input cost for vehicle manufacturing."},
        {"industry": "Building Products & Equipment", "direction": "hurts", "level": "medium",
         "reason": "Steel is a direct input cost for building products."},
        {"industry": "Farm & Heavy Construction Machinery", "direction": "hurts", "level": "medium",
         "reason": "Steel is a direct input cost for heavy equipment manufacturing."},
        {"industry": "Residential Construction", "direction": "hurts", "level": "medium",
         "reason": "Steel (rebar, framing) is a direct input cost for home construction."},
    ],
    "brent_oil": [
        {"industry": "Oil & Gas E&P", "direction": "helps", "level": "high",
         "reason": "Crude oil is this industry's own product."},
        {"industry": "Oil & Gas Integrated", "direction": "helps", "level": "high",
         "reason": "Crude oil is a major product line for an integrated oil major."},
        {"industry": "Airlines", "direction": "hurts", "level": "high",
         "reason": "Jet fuel, derived from crude oil, is one of an airline's largest operating costs."},
        {"industry": "Marine Shipping", "direction": "hurts", "level": "medium",
         "reason": "Bunker fuel, derived from crude oil, is a major direct operating cost."},
    ],
    "wti_oil": [
        {"industry": "Oil & Gas E&P", "direction": "helps", "level": "high",
         "reason": "Crude oil is this industry's own product."},
        {"industry": "Oil & Gas Integrated", "direction": "helps", "level": "high",
         "reason": "Crude oil is a major product line for an integrated oil major."},
        {"industry": "Airlines", "direction": "hurts", "level": "high",
         "reason": "Jet fuel, derived from crude oil, is one of an airline's largest operating costs."},
        {"industry": "Trucking", "direction": "hurts", "level": "high",
         "reason": "Diesel, derived from crude oil, is one of a trucking company's largest operating costs."},
    ],
    "natural_gas": [
        {"industry": "Oil & Gas E&P", "direction": "helps", "level": "medium",
         "reason": "Natural gas is a significant, but typically not sole, product for an E&P company."},
        {"industry": "Utilities - Regulated Electric", "direction": "hurts", "level": "medium",
         "reason": "Natural gas is a major fuel cost for gas-fired power generation."},
        {"industry": "Agricultural Inputs", "direction": "hurts", "level": "high",
         "reason": "Natural gas is the main feedstock cost for ammonia-based fertiliser production."},
        {"industry": "Specialty Chemicals", "direction": "hurts", "level": "medium",
         "reason": "Natural gas is a direct feedstock and fuel cost for chemical manufacturing."},
    ],
    "thermal_coal": [
        {"industry": "Thermal Coal", "direction": "helps", "level": "high",
         "reason": "Thermal coal is this industry's own product."},
        {"industry": "Utilities - Regulated Electric", "direction": "hurts", "level": "medium",
         "reason": "Thermal coal is a direct fuel cost for coal-fired power generation."},
    ],
    "gasoline": [
        {"industry": "Oil & Gas Refining & Marketing", "direction": "helps", "level": "high",
         "reason": "Gasoline is a refined product this industry sells, not a feedstock it buys."},
    ],
    "heating_oil": [
        {"industry": "Oil & Gas Refining & Marketing", "direction": "helps", "level": "high",
         "reason": "Diesel/heating oil is a refined product this industry sells, not a feedstock it buys."},
        {"industry": "Trucking", "direction": "hurts", "level": "high",
         "reason": "Diesel is one of a trucking company's largest operating costs."},
        {"industry": "Railroads", "direction": "hurts", "level": "medium",
         "reason": "Diesel fuel is a major direct operating cost for a railroad."},
        {"industry": "Marine Shipping", "direction": "hurts", "level": "medium",
         "reason": "Marine diesel/bunker fuel is a major direct operating cost."},
    ],
    "uranium": [
        {"industry": "Uranium", "direction": "helps", "level": "high",
         "reason": "Uranium is this industry's own product."},
        {"industry": "Utilities - Regulated Electric", "direction": "hurts", "level": "low",
         "reason": "Nuclear fuel cost is a real but small share of nuclear generation cost relative to capital costs."},
    ],
    "lithium": [
        {"industry": "Other Industrial Metals & Mining", "direction": "helps", "level": "high",
         "reason": "A diversified-miner default for lithium producers without a dedicated 'Lithium' industry tag."},
        {"industry": "Auto Manufacturers", "direction": "hurts", "level": "medium",
         "reason": "Lithium is a direct input cost for EV battery packs."},
    ],
    "rare_earths": [
        {"industry": "Other Industrial Metals & Mining", "direction": "helps", "level": "high",
         "reason": "A diversified-miner default for rare earth producers without a dedicated 'Rare Earths' industry tag."},
        {"industry": "Auto Manufacturers", "direction": "hurts", "level": "low",
         "reason": "Rare earth magnets are a minor but real input cost for EV motors."},
    ],
    "wheat": [
        {"industry": "Farm Products", "direction": "helps", "level": "medium",
         "reason": "A grain handler/trader whose margins benefit from active, well-priced markets."},
        {"industry": "Packaged Foods", "direction": "hurts", "level": "medium",
         "reason": "Wheat (flour) is a direct input cost for bread, cereal and baked-goods lines."},
    ],
    "corn": [
        {"industry": "Farm Products", "direction": "helps", "level": "medium",
         "reason": "A grain handler/trader whose margins benefit from active, well-priced markets."},
        {"industry": "Agricultural Inputs", "direction": "helps", "level": "medium",
         "reason": "Higher corn prices support farmer spending on seed, fertiliser and crop inputs."},
        {"industry": "Packaged Foods", "direction": "hurts", "level": "medium",
         "reason": "Corn (and corn syrup) is a direct input cost for packaged food lines."},
    ],
    "soybeans": [
        {"industry": "Farm Products", "direction": "helps", "level": "medium",
         "reason": "A grain handler/trader whose margins benefit from active, well-priced markets."},
        {"industry": "Agricultural Inputs", "direction": "helps", "level": "medium",
         "reason": "Higher soybean prices support farmer spending on seed, fertiliser and crop inputs."},
        {"industry": "Packaged Foods", "direction": "hurts", "level": "medium",
         "reason": "Soybean oil/meal is a direct input cost for packaged food lines."},
    ],
    "soybean_oil": [
        {"industry": "Farm Products", "direction": "helps", "level": "medium",
         "reason": "A grain processor/crusher whose margins benefit from active, well-priced markets."},
        {"industry": "Packaged Foods", "direction": "hurts", "level": "medium",
         "reason": "Soybean oil is a direct input cost for packaged food lines."},
    ],
    "soybean_meal": [
        {"industry": "Farm Products", "direction": "helps", "level": "medium",
         "reason": "A grain processor/crusher whose margins benefit from active, well-priced markets."},
        {"industry": "Packaged Foods", "direction": "hurts", "level": "medium",
         "reason": "Soybean meal is a direct input cost for animal-feed-adjacent packaged food lines."},
    ],
    "oats": [
        {"industry": "Farm Products", "direction": "helps", "level": "low",
         "reason": "A grain handler/trader whose margins include oats among several grains."},
        {"industry": "Packaged Foods", "direction": "hurts", "level": "medium",
         "reason": "Oats are a direct input cost for cereal and snack lines."},
    ],
    "rice": [
        {"industry": "Farm Products", "direction": "helps", "level": "low",
         "reason": "A grain handler/trader whose margins include rice among several grains."},
        {"industry": "Restaurants", "direction": "hurts", "level": "low",
         "reason": "Rice is a menu ingredient, a minor share of total food cost for most restaurant chains."},
    ],
    "sugar": [
        {"industry": "Farm Products", "direction": "helps", "level": "medium",
         "reason": "A sugar/ethanol producer or trader whose margins benefit from active, well-priced markets."},
        {"industry": "Confectioners", "direction": "hurts", "level": "medium",
         "reason": "Sugar is a direct input cost for confectionery products."},
        {"industry": "Beverages - Non-Alcoholic", "direction": "hurts", "level": "medium",
         "reason": "Sugar is a direct input cost for sweetened beverage lines."},
    ],
    "cotton": [
        {"industry": "Farm Products", "direction": "helps", "level": "low",
         "reason": "A cotton grower/handler whose margins benefit from active, well-priced markets."},
        {"industry": "Apparel Manufacturing", "direction": "hurts", "level": "medium",
         "reason": "Cotton is a direct raw-material input cost for apparel manufacturing."},
        {"industry": "Apparel Retail", "direction": "hurts", "level": "medium",
         "reason": "Cotton cost pressure flows through to an apparel retailer's cost of goods."},
        {"industry": "Textile Manufacturing", "direction": "hurts", "level": "high",
         "reason": "Cotton is a direct, major raw-material input cost for textile manufacturing."},
    ],
    "orange_juice": [
        {"industry": "Farm Products", "direction": "helps", "level": "low",
         "reason": "A citrus grower/handler whose margins benefit from active, well-priced markets."},
        {"industry": "Beverages - Non-Alcoholic", "direction": "hurts", "level": "low",
         "reason": "Orange juice is a direct but small input cost relative to a broader beverage portfolio."},
    ],
    "cocoa": [
        {"industry": "Confectioners", "direction": "hurts", "level": "high",
         "reason": "Cocoa is a direct, major input cost for chocolate/confectionery products."},
    ],
    "lumber": [
        {"industry": "Lumber & Wood Production", "direction": "helps", "level": "high",
         "reason": "Lumber is this industry's own product."},
        {"industry": "Residential Construction", "direction": "hurts", "level": "medium",
         "reason": "Lumber is a major, direct input cost for home construction."},
        {"industry": "Building Products & Equipment", "direction": "hurts", "level": "medium",
         "reason": "Lumber is a direct input cost for building products."},
    ],
    "live_cattle": [
        {"industry": "Packaged Foods", "direction": "hurts", "level": "medium",
         "reason": "Beef is a direct input cost for packaged/processed meat lines."},
        {"industry": "Restaurants", "direction": "hurts", "level": "low",
         "reason": "Beef is a menu ingredient cost for beef-focused restaurant chains."},
    ],
    "feeder_cattle": [
        {"industry": "Packaged Foods", "direction": "hurts", "level": "medium",
         "reason": "Feeder cattle feed into the same beef supply chain as a direct input cost."},
    ],
    "lean_hogs": [
        {"industry": "Packaged Foods", "direction": "hurts", "level": "medium",
         "reason": "Pork is a direct input cost for packaged/processed meat lines."},
        {"industry": "Restaurants", "direction": "hurts", "level": "low",
         "reason": "Pork is a menu ingredient cost for pork-focused restaurant chains."},
    ],
    "milk_class_iii": [
        {"industry": "Farm Products", "direction": "helps", "level": "medium",
         "reason": "A dairy processor/cooperative whose margins benefit from active, well-priced markets."},
        {"industry": "Packaged Foods", "direction": "hurts", "level": "medium",
         "reason": "Milk/dairy is a direct input cost for dairy and cheese product lines."},
        {"industry": "Restaurants", "direction": "hurts", "level": "medium",
         "reason": "Cheese is a direct, major input cost for pizza and dairy-heavy restaurant chains."},
    ],
    "coffee": [
        {"industry": "Farm Products", "direction": "helps", "level": "low",
         "reason": "A coffee grower/handler whose margins benefit from active, well-priced markets."},
        {"industry": "Restaurants", "direction": "hurts", "level": "medium",
         "reason": "Coffee beans are a direct input cost for coffee-shop chains."},
        {"industry": "Packaged Foods", "direction": "hurts", "level": "low",
         "reason": "Coffee is a direct but typically minor input cost relative to a broader food portfolio."},
    ],
    # TASK 116 (Director-directed, 26 Dec 2026, item 8): "named +
    # industry exposure (Marine Shipping companies, levels High/Medium/
    # Low with reasons)" - the INDUSTRY layer's own DEFAULT for a
    # typical Marine Shipping company (medium: most ship owners carry
    # mixed fleets with only partial dry-bulk/tanker exposure), refined
    # per-company by the NAMED_EXPOSURE pure-plays above (GOGL/STNG/DHT/
    # INSW/TNK/FRO all override this default to "high" for their own
    # ticker+commodity).
    "dry_bulk_freight": [
        {"industry": "Marine Shipping", "direction": "helps", "level": "medium",
         "reason": "A typical Marine Shipping company carries some dry bulk capacity; dry bulk freight rates are a real but not always dominant share of its revenue mix."},
    ],
    "tanker_freight": [
        {"industry": "Marine Shipping", "direction": "helps", "level": "medium",
         "reason": "A typical Marine Shipping company carries some tanker capacity; tanker freight rates are a real but not always dominant share of its revenue mix."},
    ],
}

# Starting notes for the FIRST AI refresh only (the mock's own sample
# tailwind/headwind sentences) - fed to the model as context, never
# shown to a reader as-is, and never reused once real drivers exist.
STARTING_NOTES = {
    "gold": {
        "tailwind": "Central banks keep buying to diversify reserves.",
        "headwind": "Higher real interest rates raise the cost of holding it.",
    },
    "silver": {
        "tailwind": "Solar and electronics demand on top of investor buying.",
        "headwind": "Panel makers are using less silver per unit.",
    },
    "copper": {
        "tailwind": "Grids, data centres and EVs need more than mines are adding.",
        "headwind": "A weak property market in China.",
    },
    "iron_ore": {
        "tailwind": "Low port stocks would force mills to restock.",
        "headwind": "New supply arriving as steel demand flattens.",
    },
    "aluminium": {
        "tailwind": "Output limits in China cap supply growth.",
        "headwind": "High power costs and tariffs disrupt trade flows.",
    },
    "steel_hrc": {
        "tailwind": "Tariffs on imported steel support domestic mill pricing.",
        "headwind": "Weak construction and auto demand cap mill utilization.",
    },
    "brent_oil": {
        "tailwind": "Producer discipline and low spare investment.",
        "headwind": "Supply growing faster than demand.",
    },
    "natural_gas": {
        "tailwind": "New LNG export plants and power demand.",
        "headwind": "Storage is comfortable unless winter turns cold.",
    },
    "thermal_coal": {
        "tailwind": "Few new mines are being financed.",
        "headwind": "Renewables and gas are replacing it in power.",
    },
    "wti_oil": {
        "tailwind": "OPEC+ production discipline tightens supply.",
        "headwind": "US shale output keeps growing faster than demand.",
    },
    "gasoline": {
        "tailwind": "Peak summer driving season lifts demand.",
        "headwind": "Refinery capacity additions widen supply.",
    },
    "heating_oil": {
        "tailwind": "A colder-than-usual winter lifts heating demand.",
        "headwind": "Milder winters and heat-pump adoption cut demand.",
    },
    "uranium": {
        "tailwind": "Reactor restarts and life extensions lift demand.",
        "headwind": "Utilities can delay contracts when prices spike.",
    },
    "lithium": {
        "tailwind": "Energy storage demand is growing quickly.",
        "headwind": "Idle mines can restart as soon as prices rise.",
    },
    "rare_earths": {
        "tailwind": "EV motors and wind turbines need more magnet metal.",
        "headwind": "Export controls can both restrict and oversupply the market depending on policy.",
    },
    "wheat": {
        "tailwind": "Any Black Sea disruption lifts prices fast.",
        "headwind": "Large harvests and full export pipelines.",
    },
    "corn": {
        "tailwind": "Strong ethanol and export demand draws down stocks.",
        "headwind": "A record US harvest leaves large carryover stocks.",
    },
    "soybeans": {
        "tailwind": "Strong Chinese import demand supports prices.",
        "headwind": "A large South American harvest adds to global supply.",
    },
    "soybean_oil": {
        "tailwind": "Biodiesel mandates lift demand for vegetable oil.",
        "headwind": "Competing vegetable oils (palm, canola) cap prices.",
    },
    "soybean_meal": {
        "tailwind": "Strong livestock herd growth lifts feed demand.",
        "headwind": "A large soybean harvest leaves ample crush supply.",
    },
    "cocoa": {
        "tailwind": "Poor West African harvests keep supply tight.",
        "headwind": "High prices are encouraging new plantings elsewhere.",
    },
    "lumber": {
        "tailwind": "A pickup in US homebuilding lifts demand.",
        "headwind": "High mortgage rates slow new home construction.",
    },
    "live_cattle": {
        "tailwind": "A smaller US cattle herd keeps supply tight.",
        "headwind": "Herd rebuilding eventually adds more cattle to the market.",
    },
    "feeder_cattle": {
        "tailwind": "Strong demand to restock feedlots supports prices.",
        "headwind": "Cheaper corn can lower the cost of finishing cattle, weighing on feeder prices.",
    },
    "lean_hogs": {
        "tailwind": "Strong export demand for US pork supports prices.",
        "headwind": "A larger hog herd adds to supply.",
    },
    "coffee": {
        "tailwind": "Repeated weather damage in Brazil and Vietnam.",
        "headwind": "High prices encourage planting and cut demand.",
    },
    "platinum": {
        "tailwind": "South African power disruptions constrain mine supply.",
        "headwind": "Slowing diesel-engine demand lowers catalytic-converter loadings.",
    },
    "palladium": {
        "tailwind": "Russian supply risk keeps the market on edge.",
        "headwind": "EV adoption reduces internal-combustion catalytic converter demand.",
    },
    "oats": {
        "tailwind": "A smaller Canadian crop tightens North American supply.",
        "headwind": "Growing oat-milk demand is offset by weak cereal demand.",
    },
    "rice": {
        "tailwind": "Export restrictions from major Asian producers tighten supply.",
        "headwind": "A large global harvest adds to carryover stocks.",
    },
    "sugar": {
        "tailwind": "A weaker Brazilian real encourages ethanol diversion over sugar export.",
        "headwind": "A large global harvest adds to supply.",
    },
    "cotton": {
        "tailwind": "A smaller US planted acreage tightens supply.",
        "headwind": "Weak apparel demand and synthetic-fibre substitution cap prices.",
    },
    "orange_juice": {
        "tailwind": "Citrus greening disease keeps Florida supply structurally tight.",
        "headwind": "Falling US per-capita juice consumption weighs on demand.",
    },
    "milk_class_iii": {
        "tailwind": "Strong cheese export demand supports prices.",
        "headwind": "Herd expansion and higher milk-per-cow yields add to supply.",
    },
    # TASK 116 (Director-directed, 26 Dec 2026, item 8).
    "dry_bulk_freight": {
        "tailwind": "Strong iron ore/coal shipping demand and limited newbuild deliveries tighten tonnage.",
        "headwind": "A wave of newbuild deliveries outpaces cargo growth.",
    },
    "tanker_freight": {
        "tailwind": "Longer average voyage distances (sanctions-driven rerouting) soak up tonnage.",
        "headwind": "New tanker newbuild deliveries outpace oil trade growth.",
    },
}
