"""
commodities_config.py - static configuration for the Commodities tab
(TASK 105, 18 Dec 2026): the 12 commodities (5 groups), their Yahoo
futures ticker or a listed-fund proxy, display unit, AI news-search
words, and the "who a higher price helps / hurts" exposure lists.

DRAFT exposure lists and proxy tickers: started from the Director's
own mock (commodities_mock.html) and extended with well-known,
distinctly-exposed companies already in this site's own universes.
This is data, not logic - safe to correct without touching any other
module. TASK 105's own report proposes these to the Director for
review before INCREMENTAL_MARGIN_LIVE-style owner-only switches are
ever turned on for the public. Nothing here is invented: every
"hurts" slot left empty below is left empty BECAUSE no company this
site covers has a confident, direct exposure - never filled with a
guess.

COMMODITIES[i]["yahoo_ticker"] is None exactly when a direct Yahoo
futures contract doesn't exist for that commodity; "proxy_ticker" is
then a listed FUND (one that tracks the commodity itself or a basket
of its producers - e.g. uranium's URA, lithium's LIT) used as a
stand-in, shown on the page labelled "Proxy: <proxy_name>" per the
Director's spec. A single company's own share price is NEVER used as
a commodity-price proxy (Director fix, 19 Dec 2026, TASK 105 item 3:
the original draft wrongly used FMG.AX/Fortescue and WHC.AX/
Whitehaven Coal as iron ore's and thermal coal's own "price" - a
company's share price reflects far more than one commodity and is not
that commodity's price). iron_ore and thermal_coal have a configured
yahoo_ticker (TIO=F, MTF=F) and NO proxy at all - if that futures
ticker has no good data on Railway, the commodity simply shows "Price
not available" rather than falling back to any company's shares; the
AI commentary may still run for it, discussing drivers from headlines
without any price figure (see commodities_engine.build_refresh_
context()'s own docstring). Every ticker here - futures and proxy
alike - is verified LIVE against Yahoo by the Admin Dashboard's own
"Check prices" test (see app.py's Commodities admin panel), never
assumed correct from this file alone.
"""

GROUPS = [
    ("precious", "Precious"),
    ("industrial_metals", "Industrial metals"),
    ("energy", "Energy"),
    ("battery_nuclear", "Battery and nuclear"),
    ("agriculture", "Agriculture"),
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
        # TASK 105B (Director-directed, urgent): coking/metallurgical
        # coal (steelmaking), distinct from thermal_coal (power-station
        # coal) above. HCC=F (CME Hard Coking Coal futures) is the
        # candidate Yahoo ticker - same "no company-share proxy"
        # convention as iron_ore/thermal_coal: if it has no good data
        # on Railway, this commodity shows "Price not available" via
        # fetch_commodity_prices()'s existing graceful fallback, never
        # falls back to any single producer's own share price. Owner:
        # verify HCC=F live via the Admin Dashboard's own "Check
        # prices" test after this deploys.
        "key": "met_coal", "name": "Met coal", "group": "energy",
        "unit": "US$ per tonne", "yahoo_ticker": "HCC=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["metallurgical coal price", "coking coal steelmaking", "coking coal supply"],
    },
    {
        "key": "uranium", "name": "Uranium", "group": "battery_nuclear",
        "unit": "US$ per pound", "yahoo_ticker": None,
        "proxy_ticker": "URA", "proxy_name": "Global X Uranium ETF",
        "search_words": ["uranium price", "uranium reactor restart", "nuclear fuel contract"],
    },
    {
        "key": "lithium", "name": "Lithium", "group": "battery_nuclear",
        "unit": "US$ per tonne, carbonate", "yahoo_ticker": None,
        "proxy_ticker": "LIT", "proxy_name": "Global X Lithium & Battery Tech ETF",
        "search_words": ["lithium price", "lithium carbonate", "battery grade lithium supply"],
    },
    {
        "key": "wheat", "name": "Wheat", "group": "agriculture",
        "unit": "US cents per bushel", "yahoo_ticker": "ZW=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["wheat price", "wheat harvest", "Black Sea grain export"],
    },
    {
        "key": "coffee", "name": "Coffee", "group": "agriculture",
        "unit": "US cents per pound", "yahoo_ticker": "KC=F",
        "proxy_ticker": None, "proxy_name": None,
        "search_words": ["coffee price", "coffee crop Brazil Vietnam", "arabica robusta supply"],
    },
]
COMMODITIES_BY_KEY = {c["key"]: c for c in COMMODITIES}

# "Who a higher price helps / hurts" - only tickers in this site's own
# universes, each with one fixed, factual sentence. See this module's
# own docstring: an empty list for a commodity means no confident
# direct-exposure company was found in our universes, not an omission.
#
# NOTE on coffee: the Director's mock shows "SBUX, NESN.SW" as that
# commodity's combined "Exposed:" overview chip, but Starbucks and
# Nestle are coffee BUYERS (roasters/retailers) - a higher coffee
# price raises their input cost, so they are correctly placed under
# "hurts" below, not "helps". Every other commodity's mock chip listed
# only producers, so no other correction was needed - flagged here for
# the Director's own review alongside the rest of this draft.
EXPOSURE = {
    "gold": {
        "helps": [
            {"ticker": "NST.AX", "name": "Northern Star Resources",
             "reason": "A pure-play Australian gold producer; profit moves directly with the gold price."},
            {"ticker": "EVN.AX", "name": "Evolution Mining",
             "reason": "A multi-mine Australian gold (and copper) producer."},
            {"ticker": "NEM", "name": "Newmont",
             "reason": "The world's largest listed gold miner by production."},
        ],
        "hurts": [],
    },
    "silver": {
        "helps": [
            {"ticker": "FRES.L", "name": "Fresnillo",
             "reason": "The world's largest primary silver producer."},
            {"ticker": "PAAS", "name": "Pan American Silver",
             "reason": "A major silver (and gold) miner across the Americas."},
        ],
        "hurts": [],
    },
    "copper": {
        "helps": [
            {"ticker": "SFR.AX", "name": "Sandfire Resources",
             "reason": "Nearly pure copper, so profit moves the most."},
            {"ticker": "FCX", "name": "Freeport-McMoRan",
             "reason": "A large producer with US and Indonesian mines."},
            {"ticker": "BHP.AX", "name": "BHP",
             "reason": "Copper is a growing share, but iron ore still matters."},
        ],
        "hurts": [
            {"ticker": "RWC.AX", "name": "Reliance Worldwide",
             "reason": "Copper is a key input for plumbing fittings."},
            {"ticker": "CARR", "name": "Carrier Global",
             "reason": "Uses copper in heating and cooling equipment."},
        ],
    },
    "iron_ore": {
        "helps": [
            {"ticker": "RIO.AX", "name": "Rio Tinto",
             "reason": "The Pilbara's largest iron ore producer by volume."},
            {"ticker": "FMG.AX", "name": "Fortescue",
             "reason": "A near-pure-play Pilbara iron ore exporter."},
            {"ticker": "VALE", "name": "Vale",
             "reason": "The world's largest iron ore producer."},
        ],
        "hurts": [
            {"ticker": "BSL.AX", "name": "BlueScope Steel",
             "reason": "Iron ore (and scrap) is a major raw-material cost for steelmaking."},
        ],
    },
    "aluminium": {
        "helps": [
            {"ticker": "S32.AX", "name": "South32",
             "reason": "A major alumina and aluminium producer."},
            {"ticker": "AA", "name": "Alcoa",
             "reason": "One of the world's largest aluminium producers."},
        ],
        "hurts": [
            {"ticker": "ORA.AX", "name": "Orora",
             "reason": "Aluminium is a direct input cost for beverage can packaging."},
        ],
    },
    "brent_oil": {
        "helps": [
            {"ticker": "WDS.AX", "name": "Woodside Energy",
             "reason": "An Australian oil and LNG producer."},
            {"ticker": "SHEL.L", "name": "Shell",
             "reason": "A major integrated oil and gas producer."},
            {"ticker": "EQNR.OL", "name": "Equinor",
             "reason": "A major North Sea oil and gas producer."},
        ],
        "hurts": [
            {"ticker": "QAN.AX", "name": "Qantas",
             "reason": "Jet fuel is one of an airline's largest operating costs."},
        ],
    },
    "natural_gas": {
        "helps": [
            {"ticker": "STO.AX", "name": "Santos",
             "reason": "A major Australian gas (and oil) producer."},
            {"ticker": "EQT", "name": "EQT Corp",
             "reason": "The largest US natural gas producer."},
        ],
        "hurts": [
            {"ticker": "IPL.AX", "name": "Incitec Pivot",
             "reason": "Natural gas is the main feedstock cost for its fertiliser plants."},
        ],
    },
    "thermal_coal": {
        "helps": [
            {"ticker": "WHC.AX", "name": "Whitehaven Coal",
             "reason": "A major Australian thermal coal exporter."},
            {"ticker": "YAL.AX", "name": "Yancoal Australia",
             "reason": "A major Australian coal producer."},
        ],
        "hurts": [],
    },
    "met_coal": {
        "helps": [
            {"ticker": "BHP.AX", "name": "BHP",
             "reason": "A major Australian coking coal producer through its Queensland joint-venture mines."},
            {"ticker": "WHC.AX", "name": "Whitehaven Coal",
             "reason": "Mostly thermal coal, but also mines and develops metallurgical coal."},
            {"ticker": "CRN.AX", "name": "Coronado Global Resources",
             "reason": "A pure-play Australian and US metallurgical (coking) coal producer."},
            {"ticker": "SMR.AX", "name": "Stanmore Resources",
             "reason": "A pure-play Australian metallurgical (coking) coal producer."},
        ],
        "hurts": [
            {"ticker": "BSL.AX", "name": "BlueScope Steel",
             "reason": "Coking coal is a major, direct input cost for its steelmaking operations."},
        ],
    },
    "uranium": {
        "helps": [
            {"ticker": "PDN.AX", "name": "Paladin Energy",
             "reason": "A uranium producer restarting Namibian production."},
            {"ticker": "CCJ", "name": "Cameco",
             "reason": "One of the world's largest listed uranium producers."},
        ],
        "hurts": [],
    },
    "lithium": {
        "helps": [
            {"ticker": "PLS.AX", "name": "Pilbara Minerals",
             "reason": "A pure-play Australian lithium (spodumene) producer."},
            {"ticker": "ALB", "name": "Albemarle",
             "reason": "One of the world's largest lithium producers."},
        ],
        "hurts": [],
    },
    "wheat": {
        "helps": [
            {"ticker": "GNC.AX", "name": "GrainCorp",
             "reason": "A grain handler and exporter whose trading margins benefit from active, well-priced markets."},
            {"ticker": "NTR", "name": "Nutrien",
             "reason": "An agricultural inputs retailer; higher wheat prices support farmer spending on inputs - an indirect link."},
        ],
        "hurts": [],
    },
    "coffee": {
        "helps": [],
        "hurts": [
            {"ticker": "SBUX", "name": "Starbucks",
             "reason": "Coffee beans are a direct, major input cost for a coffee retailer."},
            {"ticker": "NESN.SW", "name": "Nestle",
             "reason": "A major coffee roaster; coffee beans are a direct input cost."},
        ],
    },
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
    "met_coal": {
        "tailwind": "Steel demand in India and Asia; limited new mine supply.",
        "headwind": "Weak Chinese steel output; steelmakers shifting to electric furnaces.",
    },
    "uranium": {
        "tailwind": "Reactor restarts and life extensions lift demand.",
        "headwind": "Utilities can delay contracts when prices spike.",
    },
    "lithium": {
        "tailwind": "Energy storage demand is growing quickly.",
        "headwind": "Idle mines can restart as soon as prices rise.",
    },
    "wheat": {
        "tailwind": "Any Black Sea disruption lifts prices fast.",
        "headwind": "Large harvests and full export pipelines.",
    },
    "coffee": {
        "tailwind": "Repeated weather damage in Brazil and Vietnam.",
        "headwind": "High prices encourage planting and cut demand.",
    },
}
