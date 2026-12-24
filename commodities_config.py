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
        # module's own docstring). EXPOSURE/STARTING_NOTES unchanged.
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
]
COMMODITIES_BY_KEY = {c["key"]: c for c in COMMODITIES}

# TASK 105E (Director-directed, 24 Dec 2026) drop rule: of the 22
# candidates the Director listed, 8 are DELIBERATELY NOT included above
# because no confident helps/hurts company exists in this site's own
# universes (the rule's own second half) - see this module's own
# module docstring for the "never a guess" policy this follows:
#   - Platinum (PL=F), Palladium (PA=F): the major global PGM
#     producers (Anglo American Platinum, Sibanye-Stillwater, Impala
#     Platinum) are JSE-listed, not in any universe this site covers;
#     US-listed Stillwater Mining was acquired and delisted years ago.
#   - Oats (ZO=F): not a confident primary driver of ADM/Bunge's own
#     trading margins or Tyson's own feed cost the way corn/soybean
#     meal are - oats is mainly a human-food cereal grain, a weaker,
#     less direct link than this file's own "one fixed, factual
#     sentence" standard asks for.
#   - Rice (ZR=F): no confident major producer OR consumer identified
#     in this site's covered universes.
#   - Sugar (SB=F), Cotton (CT=F), Orange juice (OJ=F): their major
#     producers are mostly emerging-market-listed, outside this site's
#     covered universes; no confident major US/ASX consumer identified
#     either.
#   - Milk, Class III (DC=F): no confident major listed pure-play dairy
#     processor identified in this site's covered universes.
# If the owner/Director identifies a real, confident company for any
# of these later, they can be added the same way every other entry
# here was - this list is not a permanent exclusion, just this
# round's own honest result.
#
# TASK 105E point 4's OTHER half of the drop rule - "its ticker
# returns a price within the last 10 days in a real fetch" - could NOT
# be checked from this development environment (its network policy
# blocks every Yahoo Finance host outright, confirmed repeatedly this
# session). Every KEPT ticker above is, to the best of this task's own
# knowledge, a genuine, currently-listed, actively-traded CME/CBOT/ICE
# futures contract or ETF - but, per this module's own docstring,
# "every ticker here... is verified LIVE against Yahoo by the Admin
# Dashboard's own 'Check prices' test... never assumed correct from
# this file alone." The owner's own first post-deploy "Check prices"
# run is this task's real verification step for that half of the
# rule, exactly like every ticker already in this file before it.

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
    "steel_hrc": {
        "helps": [
            {"ticker": "NUE", "name": "Nucor",
             "reason": "The largest US steel producer by volume; profit moves directly with the steel price."},
            {"ticker": "STLD", "name": "Steel Dynamics",
             "reason": "A major US steel producer and recycler."},
        ],
        "hurts": [
            {"ticker": "BSL.AX", "name": "BlueScope Steel",
             "reason": "BlueScope both makes and buys steel inputs; a higher US benchmark price raises its own feedstock cost where it is a buyer, not a producer."},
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
    "wti_oil": {
        "helps": [
            {"ticker": "COP", "name": "ConocoPhillips",
             "reason": "A major US oil and gas exploration and production company."},
            {"ticker": "DVN", "name": "Devon Energy",
             "reason": "A major US shale oil producer."},
        ],
        "hurts": [
            {"ticker": "DAL", "name": "Delta Air Lines",
             "reason": "Jet fuel, derived from crude oil, is one of an airline's largest operating costs."},
        ],
    },
    "gasoline": {
        "helps": [
            {"ticker": "VLO", "name": "Valero Energy",
             "reason": "One of the largest US refiners; a higher gasoline price widens its own refining margin."},
            {"ticker": "MPC", "name": "Marathon Petroleum",
             "reason": "A major US refiner; sells gasoline as a refined product, not a feedstock buyer of it."},
        ],
        "hurts": [],
    },
    "heating_oil": {
        "helps": [
            {"ticker": "PSX", "name": "Phillips 66",
             "reason": "A major US refiner producing diesel and heating oil; a higher price widens its own refining margin."},
            {"ticker": "MPC", "name": "Marathon Petroleum",
             "reason": "A major US refiner selling diesel and heating oil as refined products."},
        ],
        "hurts": [],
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
    "rare_earths": {
        "helps": [
            {"ticker": "MP", "name": "MP Materials",
             "reason": "The largest rare earth producer in the Western Hemisphere."},
            {"ticker": "LYC.AX", "name": "Lynas Rare Earths",
             "reason": "The largest rare earth producer outside China."},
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
    "corn": {
        "helps": [
            {"ticker": "ADM", "name": "Archer-Daniels-Midland",
             "reason": "A major global grain trader and processor whose trading margins benefit from active, well-priced markets."},
            {"ticker": "BG", "name": "Bunge Global",
             "reason": "A major global grain trader and processor."},
        ],
        "hurts": [
            {"ticker": "TSN", "name": "Tyson Foods",
             "reason": "Corn is a major, direct input cost for livestock feed."},
        ],
    },
    "soybeans": {
        "helps": [
            {"ticker": "ADM", "name": "Archer-Daniels-Midland",
             "reason": "A major global soybean trader and processor."},
            {"ticker": "BG", "name": "Bunge Global",
             "reason": "A major global soybean trader and processor."},
        ],
        "hurts": [
            {"ticker": "TSN", "name": "Tyson Foods",
             "reason": "Soybean meal (crushed from soybeans) is a major, direct input cost for livestock feed."},
        ],
    },
    "soybean_oil": {
        "helps": [
            {"ticker": "ADM", "name": "Archer-Daniels-Midland",
             "reason": "A major global soybean crusher selling soybean oil as a refined product."},
            {"ticker": "BG", "name": "Bunge Global",
             "reason": "A major global soybean crusher selling soybean oil as a refined product."},
        ],
        "hurts": [],
    },
    "soybean_meal": {
        "helps": [
            {"ticker": "ADM", "name": "Archer-Daniels-Midland",
             "reason": "A major global soybean crusher selling soybean meal as a refined product."},
            {"ticker": "BG", "name": "Bunge Global",
             "reason": "A major global soybean crusher selling soybean meal as a refined product."},
        ],
        "hurts": [
            {"ticker": "TSN", "name": "Tyson Foods",
             "reason": "Soybean meal is a major, direct input cost for livestock feed."},
        ],
    },
    "cocoa": {
        "helps": [],
        "hurts": [
            {"ticker": "HSY", "name": "The Hershey Company",
             "reason": "Cocoa is a direct, major input cost for a chocolate maker."},
        ],
    },
    "lumber": {
        "helps": [
            {"ticker": "WY", "name": "Weyerhaeuser",
             "reason": "One of the largest private timber and lumber producers in North America."},
        ],
        "hurts": [
            {"ticker": "DHI", "name": "D.R. Horton",
             "reason": "Lumber is a major, direct input cost for a homebuilder."},
            {"ticker": "LEN", "name": "Lennar",
             "reason": "Lumber is a major, direct input cost for a homebuilder."},
        ],
    },
    "live_cattle": {
        "helps": [],
        "hurts": [
            {"ticker": "TSN", "name": "Tyson Foods",
             "reason": "Live cattle are a direct, major input cost for a beef processor."},
        ],
    },
    "feeder_cattle": {
        "helps": [],
        "hurts": [
            {"ticker": "TSN", "name": "Tyson Foods",
             "reason": "Feeder cattle are a direct input cost for a beef processor's own supply chain."},
        ],
    },
    "lean_hogs": {
        "helps": [],
        "hurts": [
            {"ticker": "TSN", "name": "Tyson Foods",
             "reason": "Live hogs are a direct, major input cost for a pork processor."},
        ],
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
}
