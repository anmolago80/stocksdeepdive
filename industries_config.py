"""
industries_config.py - static configuration for the Industries tab
(TASK 107, 19 Dec 2026): the 7 groups and 37 industries, their Yahoo
`info["industry"]` names, fixed ticker overrides, display universes,
AI news-search words, the USA cross-check funds, and the first-refresh
starting tailwind/headwind notes.

REPLACES every earlier TASK 107 attempt, including the 29-industry
version - this is the only Industries config in the codebase.

How an industry is assigned (industries_engine.classify_industry()):
  1. A FIXED ticker list (INDUSTRY_FIXED_TICKERS), when the ticker is
     in it, always wins over the Yahoo name - this is how Cybersecurity,
     Payments, Lithium and batteries get their own companies (none of
     these have a dedicated, hand-maintained Yahoo "industry" string),
     and how Shipping catches the tanker/gas-carrier owners Yahoo
     misfiles under Oil & Gas Midstream (the Director's own named
     examples: STNG, DHT, INSW, TNK - confirmed present in this site's
     own Russell 2000 static universe file, still classified there
     only by the broad "Energy" sector, not a finer industry - exactly
     the gap this fixed list exists to close).
  2. Otherwise, the ticker's own stored Yahoo `info["industry"]`
     string (industry_store.py) is looked up against YAHOO_INDUSTRY_TO_KEY
     - an exact-string map built from INDUSTRY_YAHOO_NAMES below, plus
     the three documented PREFIX families (Insurance -, REIT -,
     Utilities -) and the "Beverages" family, each matched by prefix
     since Yahoo has many sub-variants of each that all belong to one
     site industry.
  3. No match (new/renamed Yahoo industry, or a company with no stored
     Yahoo industry yet) -> unmapped. industries_engine's own nightly
     gap check logs every unmapped Yahoo industry string with company
     counts by universe, so a real gap is visible and fixable without
     guessing (see the Director's own "Gap check" instruction).

DRAFT fixed ticker lists (Cybersecurity, Payments, Lithium and
batteries, Shipping's tanker/gas-carrier supplement): proposed here
for the Director's own review, same "draft data, safe to correct
without touching any other module" precedent TASK 105's own EXPOSURE
draft used. Tickers were chosen as well-known pure-plays verified (
where checkable) against this site's own static Russell 2000 universe
file; AU/UK/Europe/Canada coverage is necessarily thinner since this
site has no offline constituent list for those universes to check
against - the admin test's own "company counts by industry/universe"
and "unmapped Yahoo industries" reports are the real verification,
once run for real on Railway.
"""

GROUPS = [
    ("technology", "Technology"),
    ("financials", "Financials"),
    ("healthcare", "Healthcare"),
    ("energy_resources", "Energy and resources"),
    ("industrials", "Industrials"),
    ("consumer_property", "Consumer and property"),
    ("defensive", "Defensive"),
]
GROUP_LABELS = dict(GROUPS)

# ----------------------------------------------------------------------
# The 37 industries. "yahoo_names": exact-match Yahoo info["industry"]
# strings. "yahoo_prefixes": Yahoo industry families matched by prefix
# (e.g. every "Insurance - ..." string) - used ONLY where the spec
# itself says "every '<prefix> - ...'" or "Beverages (all)".
# "fund": the USA cross-check fund ticker, or None when the spec says
# "no fund" for that industry.
# ----------------------------------------------------------------------
INDUSTRIES = [
    # TECHNOLOGY
    {"key": "semiconductors", "name": "Semiconductors", "group": "technology",
     "yahoo_names": ["Semiconductors", "Semiconductor Equipment & Materials"], "yahoo_prefixes": [],
     "fund": "SMH", "search_words": ["semiconductor demand", "chip export controls", "AI chip supply"]},
    {"key": "software", "name": "Software", "group": "technology",
     "yahoo_names": ["Software - Application", "Software - Infrastructure"], "yahoo_prefixes": [],
     "fund": "IGV", "search_words": ["software spending", "enterprise software demand", "SaaS pricing"]},
    {"key": "internet", "name": "Internet", "group": "technology",
     "yahoo_names": ["Internet Content & Information", "Internet Retail"], "yahoo_prefixes": [],
     "fund": "FDN", "search_words": ["online advertising", "e-commerce demand", "internet regulation"]},
    {"key": "cybersecurity", "name": "Cybersecurity", "group": "technology",
     "yahoo_names": [], "yahoo_prefixes": [],
     "fund": "CIBR", "search_words": ["cybersecurity spending", "data breach", "ransomware attack"]},
    {"key": "hardware_electronics", "name": "Hardware and electronics", "group": "technology",
     "yahoo_names": ["Computer Hardware", "Consumer Electronics", "Communication Equipment",
                      "Electronic Components", "Scientific & Technical Instruments",
                      "Electronics & Computer Distribution"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["data centre equipment demand", "device replacement cycle", "electronics tariffs"]},
    # FINANCIALS
    {"key": "banks", "name": "Banks", "group": "financials",
     "yahoo_names": ["Banks - Diversified", "Banks - Regional"], "yahoo_prefixes": [],
     "fund": "KBE", "search_words": ["bank lending margins", "loan losses", "interest rate outlook banks"]},
    {"key": "insurance", "name": "Insurance", "group": "financials",
     "yahoo_names": ["Insurance Brokers"], "yahoo_prefixes": ["Insurance - "],
     "fund": "KIE", "search_words": ["insurance premium rates", "catastrophe losses", "reinsurance pricing"]},
    {"key": "capital_markets", "name": "Capital markets", "group": "financials",
     "yahoo_names": ["Capital Markets", "Asset Management", "Financial Data & Stock Exchanges"], "yahoo_prefixes": [],
     "fund": "KCE", "search_words": ["trading volumes", "M&A deal activity", "asset management fees"]},
    {"key": "payments", "name": "Payments", "group": "financials",
     "yahoo_names": [], "yahoo_prefixes": [],
     "fund": "IPAY", "search_words": ["digital payments growth", "card network fees", "payment regulation"]},
    # HEALTHCARE
    {"key": "biotech", "name": "Biotech", "group": "healthcare",
     "yahoo_names": ["Biotechnology"], "yahoo_prefixes": [],
     "fund": "XBI", "search_words": ["biotech funding", "clinical trial results", "FDA approval"]},
    {"key": "pharma", "name": "Pharma", "group": "healthcare",
     "yahoo_names": ["Drug Manufacturers - General", "Drug Manufacturers - Specialty & Generic"], "yahoo_prefixes": [],
     "fund": "PPH", "search_words": ["drug pricing policy", "patent expiry", "pharma patent cliff"]},
    {"key": "medical_devices", "name": "Medical devices", "group": "healthcare",
     "yahoo_names": ["Medical Devices", "Medical Instruments & Supplies"], "yahoo_prefixes": [],
     "fund": "IHI", "search_words": ["medical device demand", "hospital capital spending", "device recall"]},
    {"key": "healthcare_providers", "name": "Healthcare providers", "group": "healthcare",
     "yahoo_names": ["Medical Care Facilities", "Healthcare Plans"], "yahoo_prefixes": [],
     "fund": "IHF", "search_words": ["hospital margins", "healthcare reimbursement", "staffing costs hospitals"]},
    # ENERGY AND RESOURCES
    {"key": "oil_gas_producers", "name": "Oil and gas producers", "group": "energy_resources",
     "yahoo_names": ["Oil & Gas E&P", "Oil & Gas Integrated"], "yahoo_prefixes": [],
     "fund": "XOP", "search_words": ["oil price outlook", "OPEC supply", "shale drilling activity"]},
    {"key": "pipelines_energy_services", "name": "Pipelines and energy services", "group": "energy_resources",
     "yahoo_names": ["Oil & Gas Midstream", "Oil & Gas Equipment & Services", "Oil & Gas Drilling",
                      "Oil & Gas Refining & Marketing"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["pipeline capacity", "oilfield services demand", "drilling rig count"]},
    {"key": "gold_miners", "name": "Gold miners", "group": "energy_resources",
     "yahoo_names": ["Gold"], "yahoo_prefixes": [],
     "fund": "GDX", "search_words": ["gold price", "gold miner costs", "central bank gold buying"]},
    {"key": "copper_miners", "name": "Copper miners", "group": "energy_resources",
     "yahoo_names": ["Copper"], "yahoo_prefixes": [],
     "fund": "COPX", "search_words": ["copper price", "copper mine supply", "copper demand grid"]},
    {"key": "diversified_miners", "name": "Diversified miners", "group": "energy_resources",
     "yahoo_names": ["Other Industrial Metals & Mining"], "yahoo_prefixes": [],
     "fund": "PICK", "search_words": ["iron ore demand", "diversified miner production", "China steel demand"]},
    {"key": "uranium", "name": "Uranium", "group": "energy_resources",
     "yahoo_names": ["Uranium"], "yahoo_prefixes": [],
     "fund": "URA", "search_words": ["uranium price", "nuclear reactor restart", "uranium supply contract"]},
    {"key": "lithium_batteries", "name": "Lithium and batteries", "group": "energy_resources",
     "yahoo_names": [], "yahoo_prefixes": [],
     "fund": "LIT", "search_words": ["lithium price", "battery demand electric vehicles", "lithium supply"]},
    {"key": "steel", "name": "Steel", "group": "energy_resources",
     "yahoo_names": ["Steel"], "yahoo_prefixes": [],
     "fund": "SLX", "search_words": ["steel price", "steel tariffs", "Chinese steel exports"]},
    {"key": "chemicals", "name": "Chemicals", "group": "energy_resources",
     "yahoo_names": ["Chemicals", "Specialty Chemicals", "Agricultural Inputs"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["chemical demand", "feedstock costs chemicals", "chemical plant capacity"]},
    # INDUSTRIALS
    {"key": "construction_engineering", "name": "Construction and engineering", "group": "industrials",
     "yahoo_names": ["Engineering & Construction", "Building Products & Equipment", "Building Materials",
                      "Infrastructure Operations"], "yahoo_prefixes": [],
     "fund": "PKB", "search_words": ["infrastructure spending", "construction backlog", "data centre construction"]},
    {"key": "machinery_equipment", "name": "Machinery and equipment", "group": "industrials",
     "yahoo_names": ["Farm & Heavy Construction Machinery", "Specialty Industrial Machinery",
                      "Electrical Equipment & Parts", "Tools & Accessories", "Metal Fabrication"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["industrial machinery orders", "capital equipment spending", "factory automation demand"]},
    {"key": "aerospace_defence", "name": "Aerospace and defence", "group": "industrials",
     "yahoo_names": ["Aerospace & Defense"], "yahoo_prefixes": [],
     "fund": "ITA", "search_words": ["defence budget", "aircraft order backlog", "defence spending increase"]},
    {"key": "airlines", "name": "Airlines", "group": "industrials",
     "yahoo_names": ["Airlines"], "yahoo_prefixes": [],
     "fund": "JETS", "search_words": ["airline travel demand", "jet fuel price", "airline capacity"]},
    {"key": "shipping", "name": "Shipping", "group": "industrials",
     "yahoo_names": ["Marine Shipping"], "yahoo_prefixes": [],
     "fund": "BOAT", "search_words": ["shipping rates", "tanker rates", "dry bulk freight rates"]},
    {"key": "transport", "name": "Transport", "group": "industrials",
     "yahoo_names": ["Railroads", "Trucking", "Integrated Freight & Logistics", "Airports & Air Services"],
     "yahoo_prefixes": [],
     "fund": "IYT", "search_words": ["freight volumes", "trucking rates", "rail carload volumes"]},
    # CONSUMER AND PROPERTY
    {"key": "retail", "name": "Retail", "group": "consumer_property",
     "yahoo_names": ["Specialty Retail", "Apparel Retail", "Department Stores", "Home Improvement Retail"],
     "yahoo_prefixes": [],
     "fund": "XRT", "search_words": ["retail sales", "consumer spending retail", "retail foot traffic"]},
    {"key": "autos", "name": "Autos", "group": "consumer_property",
     "yahoo_names": ["Auto Manufacturers", "Auto Parts"], "yahoo_prefixes": [],
     "fund": "CARZ", "search_words": ["new vehicle sales", "auto price competition", "electric vehicle demand"]},
    {"key": "travel_leisure", "name": "Travel and leisure", "group": "consumer_property",
     "yahoo_names": ["Lodging", "Resorts & Casinos", "Gambling", "Restaurants", "Travel Services", "Leisure"],
     "yahoo_prefixes": [],
     "fund": "PEJ", "search_words": ["travel demand", "hotel occupancy", "consumer discretionary spending leisure"]},
    {"key": "media_entertainment", "name": "Media and entertainment", "group": "consumer_property",
     "yahoo_names": ["Entertainment", "Broadcasting", "Publishing", "Advertising Agencies",
                      "Electronic Gaming & Multimedia"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["streaming subscriber growth", "advertising spending media", "content costs"]},
    {"key": "homebuilders", "name": "Homebuilders", "group": "consumer_property",
     "yahoo_names": ["Residential Construction"], "yahoo_prefixes": [],
     "fund": "XHB", "search_words": ["housing starts", "mortgage rates homebuilders", "new home sales"]},
    {"key": "reits", "name": "REITs", "group": "consumer_property",
     "yahoo_names": [], "yahoo_prefixes": ["REIT - "],
     "fund": "VNQ", "search_words": ["property values", "office vacancy rates", "REIT dividend yields"]},
    # DEFENSIVE
    {"key": "consumer_staples", "name": "Consumer staples", "group": "defensive",
     "yahoo_names": ["Discount Stores", "Grocery Stores", "Packaged Foods", "Household & Personal Products",
                      "Tobacco", "Farm Products"], "yahoo_prefixes": ["Beverages"],
     "fund": "XLP", "search_words": ["consumer staples demand", "grocery price inflation", "staples volume growth"]},
    {"key": "telecom", "name": "Telecom", "group": "defensive",
     "yahoo_names": ["Telecom Services"], "yahoo_prefixes": [],
     "fund": "IYZ", "search_words": ["telecom subscriber growth", "network spending telecom", "telecom price competition"]},
    {"key": "utilities", "name": "Utilities", "group": "defensive",
     "yahoo_names": [], "yahoo_prefixes": ["Utilities - "],
     "fund": "XLU", "search_words": ["electricity demand growth", "utility regulated returns", "data centre power demand"]},
]
INDUSTRIES_BY_KEY = {i["key"]: i for i in INDUSTRIES}
assert len(INDUSTRIES) == 37, f"expected 37 industries, got {len(INDUSTRIES)}"

# ----------------------------------------------------------------------
# Fixed ticker overrides - DRAFT, flagged for Director review (see this
# module's own docstring). Always wins over the Yahoo industry name.
# Shipping's list is a SUPPLEMENT to its own "Marine Shipping" Yahoo
# match, specifically for tanker/gas-carrier owners Yahoo files under
# Oil & Gas Midstream instead.
# ----------------------------------------------------------------------
INDUSTRY_FIXED_TICKERS = {
    "cybersecurity": [
        "CRWD", "PANW", "FTNT", "ZS", "S", "OKTA", "CYBR", "QLYS", "TENB", "RPD",
    ],
    "payments": [
        "V", "MA", "PYPL", "FI", "GPN", "XYZ", "ADYEN.AS", "WISE.L", "EML.AX",
    ],
    "lithium_batteries": [
        "PLS.AX", "ALB", "SQM", "ALTM", "IGO.AX", "MIN.AX", "LTH.AX",
    ],
    "shipping": [
        "STNG", "DHT", "INSW", "TNK", "FRO", "GOGL", "GASS", "FLNG",
    ],
}
# Reverse index: ticker -> industry key, built once.
TICKER_TO_FIXED_INDUSTRY = {
    t: key for key, tickers in INDUSTRY_FIXED_TICKERS.items() for t in tickers
}

# ----------------------------------------------------------------------
# Yahoo exact-name -> industry key, built from INDUSTRIES above.
# ----------------------------------------------------------------------
YAHOO_NAME_TO_INDUSTRY = {
    name: i["key"] for i in INDUSTRIES for name in i["yahoo_names"]
}
# Prefix families (checked only when no exact name match is found).
YAHOO_PREFIX_TO_INDUSTRY = [
    (prefix, i["key"]) for i in INDUSTRIES for prefix in i["yahoo_prefixes"]
]

# ----------------------------------------------------------------------
# Universes this feature shows. "Europe" is NOT a single Yahoo/peer_
# context market - it's built here from 6 separate per-country
# classifications (see industries_engine.classify_universe()).
# "Foreign US-listed" is its own independently-scanned universe, not a
# ticker-suffix class - also resolved in industries_engine.py.
# ----------------------------------------------------------------------
UNIVERSES = ["usa", "australia", "uk", "europe", "canada", "foreign_us_listed"]
UNIVERSE_LABELS = {
    "usa": "USA", "australia": "Australia", "uk": "UK", "europe": "Europe",
    "canada": "Canada", "foreign_us_listed": "Foreign US-listed",
}
EUROPE_MARKET_FOR_VALUES = {"Germany", "France", "Netherlands", "Switzerland", "Sweden", "Norway"}

# ----------------------------------------------------------------------
# Starting notes for the FIRST AI refresh only (the Director's own
# spec text, section 7) - fed to the model as context, never shown to
# a reader as-is, and never reused once real drivers exist (same
# convention as TASK 105's own STARTING_NOTES).
# ----------------------------------------------------------------------
STARTING_NOTES = {
    "semiconductors": {"tailwind": "AI and data centres need more chips.",
                        "headwind": "Oversupply in downturns; export limits."},
    "software": {"tailwind": "Subscription income; AI features can lift prices and sales.",
                 "headwind": "AI tools may replace some products; budget cuts."},
    "internet": {"tailwind": "Advertising and shopping keep moving online.",
                 "headwind": "Regulation and heavy AI spending."},
    "cybersecurity": {"tailwind": "Attacks and rules make spending hard to cut.",
                       "headwind": "Many rivals; large platforms bundling products."},
    "hardware_electronics": {"tailwind": "Data centre equipment and device replacement.",
                              "headwind": "Tariffs; buyers keep devices longer."},
    "banks": {"tailwind": "Higher rates can widen lending margins.",
              "headwind": "Bad loans rise in slowdowns; falling rates squeeze margins."},
    "insurance": {"tailwind": "Higher premiums and investment income.",
                  "headwind": "Large disasters; price competition."},
    "capital_markets": {"tailwind": "Rising markets lift fees and deals.",
                         "headwind": "Income falls quickly when markets drop."},
    "payments": {"tailwind": "Cash keeps moving to cards and phones.",
                 "headwind": "Fee regulation; new payment networks."},
    "biotech": {"tailwind": "New medicines and takeovers.",
                "headwind": "Higher rates make funding harder; failed trials."},
    "pharma": {"tailwind": "Ageing populations.", "headwind": "Patent expiries; price controls."},
    "medical_devices": {"tailwind": "Ageing populations and more procedures.",
                         "headwind": "Hospital budgets; price pressure."},
    "healthcare_providers": {"tailwind": "Growing demand for care.",
                              "headwind": "Staff costs; government payment cuts."},
    "oil_gas_producers": {"tailwind": "Fields decline without new investment.",
                           "headwind": "Supply growth; slowing demand growth."},
    "pipelines_energy_services": {"tailwind": "Gas demand and long-term contracts.",
                                   "headwind": "Producers cut drilling when prices fall; project approvals."},
    "gold_miners": {"tailwind": "A higher gold price lifts profit faster than costs.",
                     "headwind": "Energy and labour costs; gold price falls."},
    "copper_miners": {"tailwind": "Grids, data centres and electric vehicles.",
                       "headwind": "Weak construction in China; late, over-budget projects."},
    "diversified_miners": {"tailwind": "Broad demand and large low-cost mines.",
                            "headwind": "China's steel demand is maturing."},
    "uranium": {"tailwind": "Reactor restarts and new builds.",
                "headwind": "Policy changes; delayed utility purchases."},
    "lithium_batteries": {"tailwind": "Electric vehicles and grid storage.",
                           "headwind": "Oversupply; idle mines restarting."},
    "steel": {"tailwind": "Infrastructure spending; tariffs protect some local producers.",
              "headwind": "Excess Chinese supply; weak property building."},
    "chemicals": {"tailwind": "Demand recovers with industry and farming.",
                  "headwind": "Energy costs; excess capacity in Asia."},
    "construction_engineering": {"tailwind": "Infrastructure, grid and data centre work.",
                                  "headwind": "Labour shortages; fixed-price losses; higher rates."},
    "machinery_equipment": {"tailwind": "Automation, mining and electrical equipment demand.",
                             "headwind": "Orders fall in slowdowns; tariffs lift costs."},
    "aerospace_defence": {"tailwind": "Defence budgets and long order books.",
                           "headwind": "Supply delays; government spending changes."},
    "airlines": {"tailwind": "Strong travel demand, limited aircraft supply.",
                 "headwind": "Fuel and wages; recessions."},
    "shipping": {"tailwind": "Longer routes and ageing fleets tighten ship supply.",
                 "headwind": "New ship deliveries; weaker trade; routes returning to normal."},
    "transport": {"tailwind": "Trade and online shopping volumes.",
                  "headwind": "Freight rates fall when capacity grows."},
    "retail": {"tailwind": "Wage growth supports spending.",
               "headwind": "Living costs; online competition."},
    "autos": {"tailwind": "Replacement demand and new models.",
              "headwind": "Price competition; tariffs; cost of moving to electric."},
    "travel_leisure": {"tailwind": "People keep spending on experiences.",
                        "headwind": "Households cut back in slowdowns; wage costs."},
    "media_entertainment": {"tailwind": "Streaming, games and live events.",
                             "headwind": "Traditional TV decline; high content costs."},
    "homebuilders": {"tailwind": "Housing shortages in many countries.",
                      "headwind": "Mortgage rates; building costs."},
    "reits": {"tailwind": "Falling rates lift property values.",
              "headwind": "Higher debt costs; weak office demand."},
    "consumer_staples": {"tailwind": "People buy essentials in any economy.",
                          "headwind": "Shoppers trade down; input costs."},
    "telecom": {"tailwind": "Steady subscription income.",
                "headwind": "Heavy network spending; price wars."},
    "utilities": {"tailwind": "Rising power demand, including data centres.",
                  "headwind": "High debt; regulated prices."},
}
assert set(STARTING_NOTES.keys()) == set(INDUSTRIES_BY_KEY.keys()), \
    "every industry needs a starting note"
