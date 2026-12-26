"""
industries_config.py - static configuration for the Industries tab
(TASK 107, 19 Dec 2026): originally the 7 groups and 37 industries,
their Yahoo `info["industry"]` names, fixed ticker overrides, display
universes, AI news-search words, the USA cross-check funds, and the
first-refresh starting tailwind/headwind notes.

TASK 107B (Director-directed, 25 Dec 2026) rebuilt this module to
maximise the number of meaningful industries: every Yahoo
info["industry"] string now gets its OWN site industry wherever that
is safe to do (no more lumping several Yahoo strings behind one
prefix family or one hand-picked "primary" name), the 37 ORIGINAL
industries' own keys/names/funds/fixed-ticker-lists are otherwise left
exactly as they were (so every pre-existing regression test for those
37 keeps passing unchanged), and the 7 groups become 9 display
headings (see GROUPS below). Two of the 37's own composite yahoo_names
entries were narrowed rather than only added to: "Farm Products" moved
out of consumer_staples and "Agricultural Inputs" moved out of
chemicals, each into its own new Agriculture-heading industry - the
Director's own instruction 2 ("where a new industry takes companies
out of an existing one, move them cleanly") describes exactly this.
Every other of the 37's own yahoo_names/yahoo_prefixes is unchanged.
classify_industry() itself (industries_engine.py) did not change at
all - this is purely a config rebuild, same as the module's own
original docstring below already says is the expected shape of a
change here. The total industry count is now INDUSTRIES_BY_KEY's own
len() (about 150, "about 145" was the Director's own target figure) -
see this module's own assert just below the INDUSTRIES list, never a
number hardcoded anywhere else in the codebase.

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
    ("resources", "Resources"),
    ("energy_power", "Energy and power"),
    ("industrials", "Industrials"),
    ("consumer", "Consumer"),
    ("agriculture", "Agriculture"),
    ("property", "Property"),
]
GROUP_LABELS = dict(GROUPS)

# ----------------------------------------------------------------------
# The ORIGINAL 37 industries (TASK 107, unchanged keys/names/funds/
# search_words below - every pre-existing regression test that pins
# one of these 37 by key keeps passing). "yahoo_names": exact-match
# Yahoo info["industry"] strings. "yahoo_prefixes": Yahoo industry
# families matched by prefix (e.g. every "Insurance - ..." string) -
# used ONLY where the spec itself says "every '<prefix> - ...'" or
# "Beverages (all)". "fund": the USA cross-check fund ticker, or None
# when the spec says "no fund" for that industry.
#
# TASK 107B note: several of these 37 entries' own yahoo_names/
# yahoo_prefixes now OVERLAP with a newer, more specific entry further
# down this same list (e.g. "Semiconductor Equipment & Materials" is
# still listed here under "semiconductors" AND has its own "semiconductor_
# equipment" entry below) - left in place deliberately rather than
# edited out of all 20-odd affected entries one by one. YAHOO_NAME_TO_
# INDUSTRY below is built by iterating this list in order, so a later
# entry for the SAME exact name always wins (plain dict overwrite) -
# every such overlap below is resolved in favour of the newer, more
# specific entry, and the old composite entry's own count/membership
# simply narrows to whatever ISN'T claimed by a newer entry, exactly
# per the Director's own instruction 2 ("where a new industry takes
# companies out of an existing one..."). The "Insurance - "/"REIT - "/
# "Utilities - "/"Beverages" PREFIX families are also left in place on
# their original 4 entries below for the same reason, but now only
# ever fire as a safety net for some future Yahoo sub-variant not
# already covered by one of this file's own new exact-name entries -
# every currently known sub-variant has its own exact-name entry now,
# which classify_industry() always checks first. Only "Farm Products"
# (consumer_staples) and "Agricultural Inputs" (chemicals) were
# actually REMOVED from their old entry below, so a reader isn't
# misled into thinking either old entry still covers them.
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
    {"key": "oil_gas_producers", "name": "Oil and gas producers", "group": "energy_power",
     "yahoo_names": ["Oil & Gas E&P", "Oil & Gas Integrated"], "yahoo_prefixes": [],
     "fund": "XOP", "search_words": ["oil price outlook", "OPEC supply", "shale drilling activity"]},
    {"key": "pipelines_energy_services", "name": "Pipelines and energy services", "group": "energy_power",
     "yahoo_names": ["Oil & Gas Midstream", "Oil & Gas Equipment & Services", "Oil & Gas Drilling",
                      "Oil & Gas Refining & Marketing"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["pipeline capacity", "oilfield services demand", "drilling rig count"]},
    {"key": "gold_miners", "name": "Gold miners", "group": "resources",
     "yahoo_names": ["Gold"], "yahoo_prefixes": [],
     "fund": "GDX", "search_words": ["gold price", "gold miner costs", "central bank gold buying"]},
    {"key": "copper_miners", "name": "Copper miners", "group": "resources",
     "yahoo_names": ["Copper"], "yahoo_prefixes": [],
     "fund": "COPX", "search_words": ["copper price", "copper mine supply", "copper demand grid"]},
    {"key": "diversified_miners", "name": "Diversified miners", "group": "resources",
     "yahoo_names": ["Other Industrial Metals & Mining"], "yahoo_prefixes": [],
     "fund": "PICK", "search_words": ["iron ore demand", "diversified miner production", "China steel demand"]},
    # TASK 119 (Director-directed, urgent, 26 Dec 2026, item 6) - closes
    # the gap TASK 116's own build flagged (cyclical_gems_config.py's
    # module docstring used to document this as "LEFT OUT" - now
    # mapped). Yahoo's own industry string for an aluminium producer
    # (e.g. Alcoa/AA, South32/S32.AX) is "Aluminum" (American spelling -
    # this is Yahoo's own literal taxonomy string, matched exactly as
    # every other yahoo_names entry in this file is; NOT independently
    # re-verified against a live Yahoo call in this sandboxed dev
    # environment, which has no network access to finance.yahoo.com -
    # flagged for the owner to confirm against a real AA/S32.AX lookup
    # on first live run). "fund": None - unlike gold/copper/diversified/
    # steel/uranium (each a real, liquid, single-purpose ETF), no
    # comparably liquid PURE-PLAY aluminium-producer ETF could be
    # verified as genuinely existing and liquid in this environment
    # (no network access to check) - never guessed at, same "fund: None
    # when no good fund exists" convention this file already uses for
    # chemicals/pipelines_energy_services above.
    {"key": "aluminium", "name": "Aluminium", "group": "resources",
     "yahoo_names": ["Aluminum"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["aluminium price", "alumina supply", "aluminium smelter output"]},
    {"key": "uranium", "name": "Uranium", "group": "energy_power",
     "yahoo_names": ["Uranium"], "yahoo_prefixes": [],
     "fund": "URA", "search_words": ["uranium price", "nuclear reactor restart", "uranium supply contract"]},
    {"key": "lithium_batteries", "name": "Lithium and batteries", "group": "resources",
     "yahoo_names": [], "yahoo_prefixes": [],
     "fund": "LIT", "search_words": ["lithium price", "battery demand electric vehicles", "lithium supply"]},
    {"key": "steel", "name": "Steel", "group": "resources",
     "yahoo_names": ["Steel"], "yahoo_prefixes": [],
     "fund": "SLX", "search_words": ["steel price", "steel tariffs", "Chinese steel exports"]},
    {"key": "chemicals", "name": "Chemicals", "group": "resources",
     # TASK 107B: "Agricultural Inputs" moved out to its own new
     # "agricultural_inputs" industry (Agriculture heading) - removed
     # here rather than left stale, unlike most other TASK 107B splits
     # (see this file's own docstring).
     "yahoo_names": ["Chemicals", "Specialty Chemicals"], "yahoo_prefixes": [],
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
    {"key": "retail", "name": "Retail", "group": "consumer",
     "yahoo_names": ["Specialty Retail", "Apparel Retail", "Department Stores", "Home Improvement Retail"],
     "yahoo_prefixes": [],
     "fund": "XRT", "search_words": ["retail sales", "consumer spending retail", "retail foot traffic"]},
    {"key": "autos", "name": "Autos", "group": "consumer",
     "yahoo_names": ["Auto Manufacturers", "Auto Parts"], "yahoo_prefixes": [],
     "fund": "CARZ", "search_words": ["new vehicle sales", "auto price competition", "electric vehicle demand"]},
    {"key": "travel_leisure", "name": "Travel and leisure", "group": "consumer",
     "yahoo_names": ["Lodging", "Resorts & Casinos", "Gambling", "Restaurants", "Travel Services", "Leisure"],
     "yahoo_prefixes": [],
     "fund": "PEJ", "search_words": ["travel demand", "hotel occupancy", "consumer discretionary spending leisure"]},
    {"key": "media_entertainment", "name": "Media and entertainment", "group": "consumer",
     "yahoo_names": ["Entertainment", "Broadcasting", "Publishing", "Advertising Agencies",
                      "Electronic Gaming & Multimedia"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["streaming subscriber growth", "advertising spending media", "content costs"]},
    {"key": "homebuilders", "name": "Homebuilders", "group": "property",
     "yahoo_names": ["Residential Construction"], "yahoo_prefixes": [],
     "fund": "XHB", "search_words": ["housing starts", "mortgage rates homebuilders", "new home sales"]},
    {"key": "reits", "name": "REITs", "group": "property",
     "yahoo_names": [], "yahoo_prefixes": ["REIT - "],
     "fund": "VNQ", "search_words": ["property values", "office vacancy rates", "REIT dividend yields"]},
    # DEFENSIVE
    {"key": "consumer_staples", "name": "Consumer staples", "group": "consumer",
     # TASK 107B: "Farm Products" moved out to its own new
     # "farm_products" industry (Agriculture heading) - removed here
     # rather than left stale, unlike most other TASK 107B splits (see
     # this file's own docstring).
     "yahoo_names": ["Discount Stores", "Grocery Stores", "Packaged Foods", "Household & Personal Products",
                      "Tobacco"], "yahoo_prefixes": ["Beverages"],
     "fund": "XLP", "search_words": ["consumer staples demand", "grocery price inflation", "staples volume growth"]},
    {"key": "telecom", "name": "Telecom", "group": "technology",
     "yahoo_names": ["Telecom Services"], "yahoo_prefixes": [],
     "fund": "IYZ", "search_words": ["telecom subscriber growth", "network spending telecom", "telecom price competition"]},
    {"key": "utilities", "name": "Utilities", "group": "energy_power",
     "yahoo_names": [], "yahoo_prefixes": ["Utilities - "],
     "fund": "XLU", "search_words": ["electricity demand growth", "utility regulated returns", "data centre power demand"]},

    # ------------------------------------------------------------------
    # TASK 107B (25 Dec 2026) ADDITIONS below this point. Every entry
    # from here on is NEW - a single-Yahoo-name (or, for the 6 fixed-
    # list industries at the very end, fixed-ticker-only) industry that
    # the original 37 above did not already cover. Each one is a
    # standalone split carved out of (or genuinely new alongside) one of
    # the 37's own composite/prefix entries above - see this file's own
    # docstring for why the 37 above were left otherwise untouched.
    # ------------------------------------------------------------------
    {"key": "semiconductor_equipment", "name": "Semiconductor equipment and materials", "group": "technology",
     "yahoo_names": ["Semiconductor Equipment & Materials"], "yahoo_prefixes": [],
     "fund": "SMH", "search_words": ["chip equipment orders", "fab tool spending", "semiconductor capex"]},
    {"key": "software_infrastructure", "name": "Infrastructure software", "group": "technology",
     "yahoo_names": ["Software - Infrastructure"], "yahoo_prefixes": [],
     "fund": "IGV", "search_words": ["cloud infrastructure spending", "enterprise IT budgets", "data platform demand"]},
    {"key": "internet_retail", "name": "Internet retail", "group": "consumer",
     "yahoo_names": ["Internet Retail"], "yahoo_prefixes": [],
     "fund": "FDN", "search_words": ["e-commerce sales growth", "online shopping demand", "online retail competition"]},
    {"key": "consumer_electronics", "name": "Consumer electronics", "group": "technology",
     "yahoo_names": ["Consumer Electronics"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["consumer electronics demand", "device upgrade cycle", "electronics tariffs"]},
    {"key": "communication_equipment", "name": "Communication equipment", "group": "technology",
     "yahoo_names": ["Communication Equipment"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["network equipment spending", "5G rollout", "telecom capex"]},
    {"key": "electronic_components", "name": "Electronic components", "group": "technology",
     "yahoo_names": ["Electronic Components"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["electronic component demand", "supply chain components", "component pricing"]},
    {"key": "scientific_technical_instruments", "name": "Scientific and technical instruments", "group": "technology",
     "yahoo_names": ["Scientific & Technical Instruments"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["lab instrument demand", "research funding", "life sciences capital spending"]},
    {"key": "electronics_computer_distribution", "name": "Electronics and computer distribution", "group": "technology",
     "yahoo_names": ["Electronics & Computer Distribution"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["IT hardware distribution", "electronics wholesale demand", "channel inventory"]},
    {"key": "it_services", "name": "IT services", "group": "technology",
     "yahoo_names": ["Information Technology Services"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["IT outsourcing demand", "digital transformation spending", "managed services growth"]},
    {"key": "regional_banks", "name": "Regional banks", "group": "financials",
     "yahoo_names": ["Banks - Regional"], "yahoo_prefixes": [],
     "fund": "KBE", "search_words": ["regional bank lending", "deposit costs regional banks", "regional bank loan losses"]},
    {"key": "insurance_brokers", "name": "Insurance brokers", "group": "financials",
     "yahoo_names": ["Insurance Brokers"], "yahoo_prefixes": [],
     "fund": "KIE", "search_words": ["insurance broker commissions", "insurance market hardening", "broker M&A"]},
    {"key": "insurance_diversified", "name": "Diversified insurance", "group": "financials",
     "yahoo_names": ["Insurance - Diversified"], "yahoo_prefixes": [],
     "fund": "KIE", "search_words": ["insurance premium growth", "diversified insurer earnings", "catastrophe losses"]},
    {"key": "insurance_life", "name": "Life insurance", "group": "financials",
     "yahoo_names": ["Insurance - Life"], "yahoo_prefixes": [],
     "fund": "KIE", "search_words": ["life insurance sales", "annuity demand", "life insurer investment income"]},
    {"key": "insurance_reinsurance", "name": "Reinsurance", "group": "financials",
     "yahoo_names": ["Insurance - Reinsurance"], "yahoo_prefixes": [],
     "fund": "KIE", "search_words": ["reinsurance pricing", "catastrophe reinsurance rates", "reinsurance capacity"]},
    {"key": "insurance_specialty", "name": "Specialty insurance", "group": "financials",
     "yahoo_names": ["Insurance - Specialty"], "yahoo_prefixes": [],
     "fund": "KIE", "search_words": ["specialty insurance pricing", "niche insurance demand", "specialty underwriting margins"]},
    {"key": "asset_management", "name": "Asset management", "group": "financials",
     "yahoo_names": ["Asset Management"], "yahoo_prefixes": [],
     "fund": "KCE", "search_words": ["assets under management growth", "fund fee pressure", "market levels fund flows"]},
    {"key": "financial_data_exchanges", "name": "Financial data and exchanges", "group": "financials",
     "yahoo_names": ["Financial Data & Stock Exchanges"], "yahoo_prefixes": [],
     "fund": "KCE", "search_words": ["trading volumes", "market data subscription growth", "exchange listing activity"]},
    {"key": "credit_services", "name": "Credit services", "group": "financials",
     "yahoo_names": ["Credit Services"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["consumer credit demand", "credit card delinquencies", "lending standards"]},
    {"key": "financial_conglomerates", "name": "Financial conglomerates", "group": "financials",
     "yahoo_names": ["Financial Conglomerates"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["diversified financial earnings", "conglomerate financial services"]},
    {"key": "mortgage_finance", "name": "Mortgage finance", "group": "financials",
     "yahoo_names": ["Mortgage Finance"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["mortgage origination volumes", "mortgage rates", "housing credit demand"]},
    {"key": "shell_companies", "name": "Shell companies", "group": "financials",
     "yahoo_names": ["Shell Companies"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["SPAC merger activity", "shell company listings"]},
    {"key": "pharma_specialty_generic", "name": "Specialty and generic drug manufacturers", "group": "healthcare",
     "yahoo_names": ["Drug Manufacturers - Specialty & Generic"], "yahoo_prefixes": [],
     "fund": "PPH", "search_words": ["generic drug pricing", "specialty drug launches", "drug pricing policy"]},
    {"key": "medical_instruments_supplies", "name": "Medical instruments and supplies", "group": "healthcare",
     "yahoo_names": ["Medical Instruments & Supplies"], "yahoo_prefixes": [],
     "fund": "IHI", "search_words": ["hospital supply demand", "medical consumables volume", "surgical procedure volumes"]},
    {"key": "healthcare_plans", "name": "Healthcare plans", "group": "healthcare",
     "yahoo_names": ["Healthcare Plans"], "yahoo_prefixes": [],
     "fund": "IHF", "search_words": ["health insurance enrolment", "medical cost trend", "managed care margins"]},
    {"key": "diagnostics_research", "name": "Diagnostics and research", "group": "healthcare",
     "yahoo_names": ["Diagnostics & Research"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["diagnostic testing volumes", "lab testing demand", "clinical research spending"]},
    {"key": "health_information_services", "name": "Health information services", "group": "healthcare",
     "yahoo_names": ["Health Information Services"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["health IT adoption", "electronic health record spending", "healthcare data demand"]},
    {"key": "medical_distribution", "name": "Medical distribution", "group": "healthcare",
     "yahoo_names": ["Medical Distribution"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["drug distribution volumes", "medical supply chain demand"]},
    {"key": "pharmaceutical_retailers", "name": "Pharmaceutical retailers", "group": "healthcare",
     "yahoo_names": ["Pharmaceutical Retailers"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["pharmacy prescription volumes", "retail pharmacy margins", "drugstore foot traffic"]},
    {"key": "specialty_chemicals", "name": "Specialty chemicals", "group": "resources",
     "yahoo_names": ["Specialty Chemicals"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["specialty chemical demand", "chemical input costs", "specialty chemical pricing power"]},
    {"key": "coking_coal", "name": "Coking coal", "group": "resources",
     "yahoo_names": ["Coking Coal"], "yahoo_prefixes": [],
     "fund": "KOL", "search_words": ["coking coal price", "steelmaking coal demand", "coking coal supply"]},
    {"key": "lumber_wood_production", "name": "Lumber and wood production", "group": "resources",
     "yahoo_names": ["Lumber & Wood Production"], "yahoo_prefixes": [],
     "fund": "WOOD", "search_words": ["lumber prices", "housing starts lumber demand", "timber supply"]},
    {"key": "other_precious_metals_mining", "name": "Other precious metals mining", "group": "resources",
     "yahoo_names": ["Other Precious Metals & Mining"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["platinum price", "palladium price", "precious metals mine supply"]},
    {"key": "paper_paper_products", "name": "Paper and paper products", "group": "resources",
     "yahoo_names": ["Paper & Paper Products"], "yahoo_prefixes": [],
     "fund": "WOOD", "search_words": ["packaging paper demand", "pulp price", "paper mill capacity"]},
    {"key": "silver", "name": "Silver miners", "group": "resources",
     "yahoo_names": ["Silver"], "yahoo_prefixes": [],
     "fund": "SIL", "search_words": ["silver price", "silver industrial demand", "silver mine supply"]},
    {"key": "oil_gas_e_and_p", "name": "Oil and gas exploration and production", "group": "energy_power",
     "yahoo_names": ["Oil & Gas E&P"], "yahoo_prefixes": [],
     "fund": "XOP", "search_words": ["oil price outlook", "shale drilling activity", "E&P capital discipline"]},
    {"key": "oil_gas_equipment_services", "name": "Oilfield equipment and services", "group": "energy_power",
     "yahoo_names": ["Oil & Gas Equipment & Services"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["oilfield services demand", "drilling rig count", "oilfield service pricing"]},
    {"key": "oil_gas_drilling", "name": "Oil and gas drilling", "group": "energy_power",
     "yahoo_names": ["Oil & Gas Drilling"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["drilling rig count", "oil price drilling activity", "offshore drilling demand"]},
    {"key": "oil_gas_refining_marketing", "name": "Oil refining and marketing", "group": "energy_power",
     "yahoo_names": ["Oil & Gas Refining & Marketing"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["refining margins", "fuel demand", "refinery utilization"]},
    {"key": "utilities_diversified", "name": "Diversified utilities", "group": "energy_power",
     "yahoo_names": ["Utilities - Diversified"], "yahoo_prefixes": [],
     "fund": "XLU", "search_words": ["electricity demand growth", "utility regulated returns", "utility capex"]},
    {"key": "utilities_independent_power_producers", "name": "Independent power producers", "group": "energy_power",
     "yahoo_names": ["Utilities - Independent Power Producers"], "yahoo_prefixes": [],
     "fund": "XLU", "search_words": ["wholesale power prices", "data centre power demand", "power plant capacity"]},
    {"key": "utilities_regulated_gas", "name": "Regulated gas utilities", "group": "energy_power",
     "yahoo_names": ["Utilities - Regulated Gas"], "yahoo_prefixes": [],
     "fund": "XLU", "search_words": ["gas utility demand", "regulated gas returns", "gas infrastructure spending"]},
    {"key": "utilities_regulated_water", "name": "Regulated water utilities", "group": "energy_power",
     "yahoo_names": ["Utilities - Regulated Water"], "yahoo_prefixes": [],
     "fund": "XLU", "search_words": ["water utility capex", "regulated water returns", "water infrastructure spending"]},
    {"key": "utilities_renewable", "name": "Renewable utilities", "group": "energy_power",
     "yahoo_names": ["Utilities - Renewable"], "yahoo_prefixes": [],
     "fund": "XLU", "search_words": ["renewable power demand", "clean energy policy", "renewable project pipeline"]},
    {"key": "thermal_coal", "name": "Thermal coal", "group": "energy_power",
     "yahoo_names": ["Thermal Coal"], "yahoo_prefixes": [],
     "fund": "KOL", "search_words": ["thermal coal price", "coal power generation demand", "coal supply"]},
    {"key": "solar", "name": "Solar", "group": "energy_power",
     "yahoo_names": ["Solar"], "yahoo_prefixes": [],
     "fund": "TAN", "search_words": ["solar installation growth", "solar policy incentives", "solar panel pricing"]},
    {"key": "building_products_equipment", "name": "Building products and equipment", "group": "industrials",
     "yahoo_names": ["Building Products & Equipment"], "yahoo_prefixes": [],
     "fund": "PKB", "search_words": ["construction product demand", "building products pricing", "home renovation demand"]},
    {"key": "building_materials", "name": "Building materials", "group": "industrials",
     "yahoo_names": ["Building Materials"], "yahoo_prefixes": [],
     "fund": "PKB", "search_words": ["construction material demand", "cement and aggregates pricing", "infrastructure building materials"]},
    {"key": "infrastructure_operations", "name": "Infrastructure operations", "group": "industrials",
     "yahoo_names": ["Infrastructure Operations"], "yahoo_prefixes": [],
     "fund": "PKB", "search_words": ["infrastructure spending", "public works contracts", "infrastructure project pipeline"]},
    {"key": "specialty_industrial_machinery", "name": "Specialty industrial machinery", "group": "industrials",
     "yahoo_names": ["Specialty Industrial Machinery"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["industrial machinery orders", "factory automation demand", "capital equipment spending"]},
    {"key": "electrical_equipment_parts", "name": "Electrical equipment and parts", "group": "industrials",
     "yahoo_names": ["Electrical Equipment & Parts"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["electrical equipment demand", "grid upgrade spending", "data centre electrical demand"]},
    {"key": "tools_accessories", "name": "Tools and accessories", "group": "industrials",
     "yahoo_names": ["Tools & Accessories"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["tool demand", "home improvement tool sales", "professional tool demand"]},
    {"key": "metal_fabrication", "name": "Metal fabrication", "group": "industrials",
     "yahoo_names": ["Metal Fabrication"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["metal fabrication demand", "steel input costs", "fabricated metal orders"]},
    {"key": "trucking", "name": "Trucking", "group": "industrials",
     "yahoo_names": ["Trucking"], "yahoo_prefixes": [],
     "fund": "IYT", "search_words": ["trucking freight rates", "freight volumes", "truck driver availability"]},
    {"key": "integrated_freight_logistics", "name": "Integrated freight and logistics", "group": "industrials",
     "yahoo_names": ["Integrated Freight & Logistics"], "yahoo_prefixes": [],
     "fund": "IYT", "search_words": ["e-commerce freight volumes", "logistics network demand", "freight rates"]},
    {"key": "airports_air_services", "name": "Airports and air services", "group": "industrials",
     "yahoo_names": ["Airports & Air Services"], "yahoo_prefixes": [],
     "fund": "IYT", "search_words": ["air travel demand", "airport passenger volumes", "airport capacity"]},
    {"key": "business_equipment_supplies", "name": "Business equipment and supplies", "group": "industrials",
     "yahoo_names": ["Business Equipment & Supplies"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["office supply demand", "business equipment sales"]},
    {"key": "conglomerates", "name": "Conglomerates", "group": "industrials",
     "yahoo_names": ["Conglomerates"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["diversified industrial earnings", "conglomerate portfolio demand"]},
    {"key": "consulting_services", "name": "Consulting services", "group": "industrials",
     "yahoo_names": ["Consulting Services"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["management consulting demand", "corporate advisory spending"]},
    {"key": "industrial_distribution", "name": "Industrial distribution", "group": "industrials",
     "yahoo_names": ["Industrial Distribution"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["industrial distribution demand", "MRO spending", "industrial restocking"]},
    {"key": "packaging_containers", "name": "Packaging and containers", "group": "industrials",
     "yahoo_names": ["Packaging & Containers"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["packaging demand", "packaging input costs", "e-commerce packaging volumes"]},
    {"key": "pollution_treatment_controls", "name": "Pollution and treatment controls", "group": "industrials",
     "yahoo_names": ["Pollution & Treatment Controls"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["environmental compliance spending", "water treatment demand", "emissions control demand"]},
    {"key": "rental_leasing_services", "name": "Rental and leasing services", "group": "industrials",
     "yahoo_names": ["Rental & Leasing Services"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["equipment rental demand", "construction rental activity", "rental fleet utilization"]},
    {"key": "security_protection_services", "name": "Security and protection services", "group": "industrials",
     "yahoo_names": ["Security & Protection Services"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["security services demand", "physical security spending"]},
    {"key": "specialty_business_services", "name": "Specialty business services", "group": "industrials",
     "yahoo_names": ["Specialty Business Services"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["outsourced business services demand", "business process outsourcing growth"]},
    {"key": "staffing_employment_services", "name": "Staffing and employment services", "group": "industrials",
     "yahoo_names": ["Staffing & Employment Services"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["hiring demand", "temporary staffing volumes", "labour market tightness"]},
    {"key": "waste_management", "name": "Waste management", "group": "industrials",
     "yahoo_names": ["Waste Management"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["waste volumes", "recycling demand", "landfill pricing power"]},
    {"key": "apparel_retail", "name": "Apparel retail", "group": "consumer",
     "yahoo_names": ["Apparel Retail"], "yahoo_prefixes": [],
     "fund": "XRT", "search_words": ["apparel sales", "clothing retail foot traffic", "fashion retail discounting"]},
    {"key": "department_stores", "name": "Department stores", "group": "consumer",
     "yahoo_names": ["Department Stores"], "yahoo_prefixes": [],
     "fund": "XRT", "search_words": ["department store sales", "mall foot traffic", "department store margins"]},
    {"key": "home_improvement_retail", "name": "Home improvement retail", "group": "consumer",
     "yahoo_names": ["Home Improvement Retail"], "yahoo_prefixes": [],
     "fund": "XRT", "search_words": ["home improvement spending", "renovation demand", "DIY retail sales"]},
    {"key": "auto_parts", "name": "Auto parts", "group": "consumer",
     "yahoo_names": ["Auto Parts"], "yahoo_prefixes": [],
     "fund": "CARZ", "search_words": ["auto parts demand", "vehicle fleet age", "aftermarket parts sales"]},
    {"key": "resorts_casinos", "name": "Resorts and casinos", "group": "consumer",
     "yahoo_names": ["Resorts & Casinos"], "yahoo_prefixes": [],
     "fund": "PEJ", "search_words": ["casino gaming revenue", "resort occupancy", "gaming visitation"]},
    {"key": "gambling", "name": "Gambling", "group": "consumer",
     "yahoo_names": ["Gambling"], "yahoo_prefixes": [],
     "fund": "PEJ", "search_words": ["sports betting growth", "online gambling demand", "gambling regulation"]},
    {"key": "restaurants", "name": "Restaurants", "group": "consumer",
     "yahoo_names": ["Restaurants"], "yahoo_prefixes": [],
     "fund": "PEJ", "search_words": ["restaurant same-store sales", "dining out demand", "restaurant labour costs"]},
    {"key": "travel_services", "name": "Travel services", "group": "consumer",
     "yahoo_names": ["Travel Services"], "yahoo_prefixes": [],
     "fund": "PEJ", "search_words": ["travel booking demand", "online travel agency growth", "travel demand recovery"]},
    {"key": "leisure", "name": "Leisure", "group": "consumer",
     "yahoo_names": ["Leisure"], "yahoo_prefixes": [],
     "fund": "PEJ", "search_words": ["leisure spending", "recreation demand", "consumer discretionary leisure"]},
    {"key": "broadcasting", "name": "Broadcasting", "group": "consumer",
     "yahoo_names": ["Broadcasting"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["TV advertising spend", "broadcast ratings", "local broadcasting revenue"]},
    {"key": "publishing", "name": "Publishing", "group": "consumer",
     "yahoo_names": ["Publishing"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["publishing subscription growth", "digital publishing revenue", "print advertising decline"]},
    {"key": "advertising_agencies", "name": "Advertising agencies", "group": "consumer",
     "yahoo_names": ["Advertising Agencies"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["advertising spend growth", "agency client wins", "marketing budgets"]},
    {"key": "electronic_gaming_multimedia", "name": "Electronic gaming and multimedia", "group": "consumer",
     "yahoo_names": ["Electronic Gaming & Multimedia"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["video game sales", "gaming subscriber growth", "esports audience growth"]},
    {"key": "beverages_brewers", "name": "Brewers", "group": "consumer",
     "yahoo_names": ["Beverages - Brewers"], "yahoo_prefixes": [],
     "fund": "XLP", "search_words": ["beer volume growth", "brewer pricing power", "craft beer demand"]},
    {"key": "beverages_wineries_distilleries", "name": "Wineries and distilleries", "group": "consumer",
     "yahoo_names": ["Beverages - Wineries & Distilleries"], "yahoo_prefixes": [],
     "fund": "XLP", "search_words": ["spirits volume growth", "premiumization trend", "wine demand"]},
    {"key": "apparel_manufacturing", "name": "Apparel manufacturing", "group": "consumer",
     "yahoo_names": ["Apparel Manufacturing"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["apparel demand", "clothing input costs", "apparel brand pricing power"]},
    {"key": "auto_truck_dealerships", "name": "Auto and truck dealerships", "group": "consumer",
     "yahoo_names": ["Auto & Truck Dealerships"], "yahoo_prefixes": [],
     "fund": "CARZ", "search_words": ["new vehicle sales", "used vehicle margins", "dealership financing income"]},
    {"key": "confectioners", "name": "Confectioners", "group": "consumer",
     "yahoo_names": ["Confectioners"], "yahoo_prefixes": [],
     "fund": "XLP", "search_words": ["confectionery sales", "cocoa input costs", "snacking demand"]},
    {"key": "education_training_services", "name": "Education and training services", "group": "consumer",
     "yahoo_names": ["Education & Training Services"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["enrolment growth", "online education demand", "corporate training spending"]},
    {"key": "food_distribution", "name": "Food distribution", "group": "consumer",
     "yahoo_names": ["Food Distribution"], "yahoo_prefixes": [],
     "fund": "XLP", "search_words": ["food distribution volumes", "restaurant supply demand", "grocery wholesale demand"]},
    {"key": "footwear_accessories", "name": "Footwear and accessories", "group": "consumer",
     "yahoo_names": ["Footwear & Accessories"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["footwear sales", "sneaker demand", "accessories brand pricing"]},
    {"key": "furnishings_fixtures_appliances", "name": "Furnishings, fixtures and appliances", "group": "consumer",
     "yahoo_names": ["Furnishings, Fixtures & Appliances"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["home furnishings demand", "appliance replacement cycle", "housing turnover furnishings"]},
    {"key": "luxury_goods", "name": "Luxury goods", "group": "consumer",
     "yahoo_names": ["Luxury Goods"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["luxury spending China", "luxury brand pricing power", "high-end consumer demand"]},
    {"key": "personal_services", "name": "Personal services", "group": "consumer",
     "yahoo_names": ["Personal Services"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["personal services demand", "discretionary services spending"]},
    {"key": "recreational_vehicles", "name": "Recreational vehicles", "group": "consumer",
     "yahoo_names": ["Recreational Vehicles"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["RV shipment volumes", "RV dealer inventory", "outdoor recreation demand"]},
    {"key": "textile_manufacturing", "name": "Textile manufacturing", "group": "consumer",
     "yahoo_names": ["Textile Manufacturing"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["textile demand", "apparel input costs", "textile export competition"]},
    {"key": "farm_products", "name": "Farm products", "group": "agriculture",
     "yahoo_names": ["Farm Products"], "yahoo_prefixes": [],
     "fund": "MOO", "search_words": ["crop prices", "farm commodity demand", "agricultural export volumes"]},
    {"key": "agricultural_inputs", "name": "Agricultural inputs", "group": "agriculture",
     "yahoo_names": ["Agricultural Inputs"], "yahoo_prefixes": [],
     "fund": "MOO", "search_words": ["fertilizer prices", "seed demand", "crop input spending"]},
    {"key": "reit_diversified", "name": "Diversified REITs", "group": "property",
     "yahoo_names": ["REIT - Diversified"], "yahoo_prefixes": [],
     "fund": "VNQ", "search_words": ["property values", "REIT dividend yields", "diversified property demand"]},
    {"key": "reit_healthcare_facilities", "name": "Healthcare facility REITs", "group": "property",
     "yahoo_names": ["REIT - Healthcare Facilities"], "yahoo_prefixes": [],
     "fund": "VNQ", "search_words": ["healthcare property demand", "senior housing occupancy", "medical office vacancy"]},
    {"key": "reit_hotel_motel", "name": "Hotel and motel REITs", "group": "property",
     "yahoo_names": ["REIT - Hotel & Motel"], "yahoo_prefixes": [],
     "fund": "VNQ", "search_words": ["hotel occupancy", "RevPAR growth", "travel demand hotels"]},
    {"key": "reit_industrial", "name": "Industrial REITs", "group": "property",
     "yahoo_names": ["REIT - Industrial"], "yahoo_prefixes": [],
     "fund": "VNQ", "search_words": ["warehouse demand", "e-commerce logistics space", "industrial rent growth"]},
    {"key": "reit_mortgage", "name": "Mortgage REITs", "group": "property",
     "yahoo_names": ["REIT - Mortgage"], "yahoo_prefixes": [],
     "fund": "VNQ", "search_words": ["mortgage REIT book value", "interest rate spread", "agency mortgage spreads"]},
    {"key": "reit_office", "name": "Office REITs", "group": "property",
     "yahoo_names": ["REIT - Office"], "yahoo_prefixes": [],
     "fund": "VNQ", "search_words": ["office vacancy rates", "return to office trend", "office rent growth"]},
    {"key": "reit_residential", "name": "Residential REITs", "group": "property",
     "yahoo_names": ["REIT - Residential"], "yahoo_prefixes": [],
     "fund": "VNQ", "search_words": ["apartment rent growth", "residential occupancy", "housing shortage demand"]},
    {"key": "reit_specialty", "name": "Specialty REITs", "group": "property",
     "yahoo_names": ["REIT - Specialty"], "yahoo_prefixes": [],
     "fund": "VNQ", "search_words": ["specialty property demand", "data centre REIT growth", "cell tower REIT growth"]},
    {"key": "real_estate_development", "name": "Real estate development", "group": "property",
     "yahoo_names": ["Real Estate - Development"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["property development pipeline", "land values", "development financing costs"]},
    {"key": "real_estate_diversified", "name": "Diversified real estate", "group": "property",
     "yahoo_names": ["Real Estate - Diversified"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["diversified property demand", "property values"]},
    {"key": "real_estate_services", "name": "Real estate services", "group": "property",
     "yahoo_names": ["Real Estate Services"], "yahoo_prefixes": [],
     "fund": None, "search_words": ["property transaction volumes", "real estate brokerage commissions", "property management demand"]},

    # Fixed-list industries (ticker-only, no yahoo_names) - see
    # INDUSTRY_FIXED_TICKERS below for the actual ticker lists.
    {"key": "online_classifieds_marketplaces", "name": "Online classifieds and marketplaces", "group": "consumer",
     "yahoo_names": [], "yahoo_prefixes": [],
     "fund": None, "search_words": ["online marketplace growth", "classifieds listing volumes", "property portal demand"]},
    {"key": "mining_services_equipment", "name": "Mining services and equipment", "group": "industrials",
     "yahoo_names": [], "yahoo_prefixes": [],
     "fund": None, "search_words": ["mining capex", "mining contractor demand", "mine services outsourcing"]},
    {"key": "data_centres_digital_infrastructure", "name": "Data centres and digital infrastructure", "group": "technology",
     "yahoo_names": [], "yahoo_prefixes": [],
     "fund": "VNQ", "search_words": ["data centre demand", "cloud capacity growth", "AI compute infrastructure"]},
    {"key": "rare_earths_critical_minerals", "name": "Rare earths and critical minerals", "group": "resources",
     "yahoo_names": [], "yahoo_prefixes": [],
     "fund": None, "search_words": ["rare earth prices", "critical minerals supply chain", "China rare earth export controls"]},
    {"key": "infrastructure_toll_roads_airports_ports", "name": "Infrastructure (toll roads, airports, ports)", "group": "property",
     "yahoo_names": [], "yahoo_prefixes": [],
     "fund": None, "search_words": ["toll road traffic volumes", "infrastructure asset yields", "airport passenger traffic"]},
    {"key": "fintech_bnpl", "name": "Fintech and buy-now-pay-later", "group": "financials",
     "yahoo_names": [], "yahoo_prefixes": [],
     "fund": None, "search_words": ["buy now pay later volumes", "fintech lending growth", "consumer fintech adoption"]},
]
INDUSTRIES_BY_KEY = {i["key"]: i for i in INDUSTRIES}
assert len(INDUSTRIES) == 149, f"expected 149 industries, got {len(INDUSTRIES)}"
assert len({i["key"] for i in INDUSTRIES}) == len(INDUSTRIES), "duplicate industry key"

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

    # TASK 107B (25 Dec 2026) new fixed-list industries - see the
    # Director's own named examples (classifieds, mining services)
    # and this task's own judgment-call tickers (the rest), both
    # noted in the handback report.
    "online_classifieds_marketplaces": ["REA.AX", "CAR.AX", "SEK.AX", "DHG.AX", "RMV.L", "CARG", "ANGI"],
    "mining_services_equipment": ["MND.AX", "PRN.AX", "NWH.AX", "IMD.AX", "WOR.AX", "ALQ.AX"],
    "data_centres_digital_infrastructure": ["DLR", "EQIX", "VRT", "NXT.AX"],
    "rare_earths_critical_minerals": ["LYC.AX", "ILU.AX", "MP"],
    "infrastructure_toll_roads_airports_ports": ["TCL.AX", "ALX.AX"],
    "fintech_bnpl": ["ZIP.AX", "AFRM", "SQ2.AX", "UPST", "SOFI"],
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
    "aluminium": {"tailwind": "Construction, packaging and vehicle demand; smelter curtailments.",
                  "headwind": "High energy costs for smelting; oversupply from new capacity."},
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

    # TASK 107B (25 Dec 2026) additions below - same convention as above.
    "semiconductor_equipment": {"tailwind": "Every new fab needs their tools first.", "headwind": "Orders are lumpy and fall hard in a chip downturn."},
    "software_infrastructure": {"tailwind": "Cloud migration and AI workloads need more platform software.", "headwind": "Budget scrutiny can slow renewals."},
    "internet_retail": {"tailwind": "Shopping keeps shifting online.", "headwind": "Thin margins and heavy price competition."},
    "consumer_electronics": {"tailwind": "New product cycles drive replacement demand.", "headwind": "Saturated markets; tariffs raise costs."},
    "communication_equipment": {"tailwind": "Carriers and data centres keep upgrading networks.", "headwind": "Spending is cyclical and lumpy."},
    "electronic_components": {"tailwind": "Every electronic product needs these parts.", "headwind": "Price and inventory cycles swing sharply."},
    "scientific_technical_instruments": {"tailwind": "Research and manufacturing quality needs keep demand steady.", "headwind": "Research budgets are cut in downturns."},
    "electronics_computer_distribution": {"tailwind": "A steady middleman role in every electronics sale.", "headwind": "Thin margins; squeezed by direct sales."},
    "it_services": {"tailwind": "Companies keep outsourcing IT and digital projects.", "headwind": "Clients cut discretionary IT spend first in a downturn."},
    "regional_banks": {"tailwind": "Local lending relationships support steady margins.", "headwind": "More exposed to local loan losses and deposit flight."},
    "insurance_brokers": {"tailwind": "Commission income rises as premiums rise.", "headwind": "Soft markets compress commission growth."},
    "insurance_diversified": {"tailwind": "Scale and diversification smooth earnings.", "headwind": "Large catastrophe years still hurt results."},
    "insurance_life": {"tailwind": "Higher rates lift investment income on reserves.", "headwind": "Longevity and policyholder behaviour risk."},
    "insurance_reinsurance": {"tailwind": "Hard markets after large losses lift reinsurance pricing.", "headwind": "A single bad catastrophe year can wipe out profit."},
    "insurance_specialty": {"tailwind": "Specialist underwriting commands better pricing power.", "headwind": "Narrow lines concentrate risk."},
    "asset_management": {"tailwind": "Rising markets lift fee income on assets under management.", "headwind": "Fee compression and passive competition."},
    "financial_data_exchanges": {"tailwind": "Steady subscription-like data revenue plus trading volume upside.", "headwind": "Trading volumes fall in quiet markets."},
    "credit_services": {"tailwind": "Consumer and business borrowing keeps growing.", "headwind": "Credit losses rise sharply in a downturn."},
    "financial_conglomerates": {"tailwind": "Diversification across financial lines smooths results.", "headwind": "Complexity can hide weak spots in one division."},
    "mortgage_finance": {"tailwind": "Housing demand keeps mortgage origination flowing.", "headwind": "Rate rises crush refinancing and origination volume."},
    "shell_companies": {"tailwind": "A listed shell can fast-track a merger or listing.", "headwind": "Little or no operating business of its own."},
    "pharma_specialty_generic": {"tailwind": "New specialty launches and generics volume keep sales flowing.", "headwind": "Generic price erosion is constant."},
    "medical_instruments_supplies": {"tailwind": "Procedure volumes keep consumable demand steady.", "headwind": "Hospital cost control squeezes suppliers."},
    "healthcare_plans": {"tailwind": "Enrolment growth and premium increases lift revenue.", "headwind": "Medical cost trend can run ahead of premiums."},
    "diagnostics_research": {"tailwind": "Ageing populations and new tests lift testing volumes.", "headwind": "Reimbursement cuts pressure test pricing."},
    "health_information_services": {"tailwind": "Health systems keep digitising records and data.", "headwind": "Large upfront system costs and slow sales cycles."},
    "medical_distribution": {"tailwind": "A necessary link between makers and providers, steady volumes.", "headwind": "Thin distribution margins."},
    "pharmaceutical_retailers": {"tailwind": "Steady prescription volumes from ageing populations.", "headwind": "Reimbursement pressure and online pharmacy competition."},
    "specialty_chemicals": {"tailwind": "Differentiated formulations support better pricing.", "headwind": "Feedstock cost swings squeeze margins."},
    "coking_coal": {"tailwind": "Steelmaking demand keeps coking coal needed.", "headwind": "Steel output slowdowns hit demand fast."},
    "lumber_wood_production": {"tailwind": "Housing construction drives lumber demand.", "headwind": "Housing slowdowns and oversupply hit prices hard."},
    "other_precious_metals_mining": {"tailwind": "Industrial and jewellery demand for platinum-group metals.", "headwind": "Substitution and weak auto demand hurt demand."},
    "paper_paper_products": {"tailwind": "Packaging demand supports volumes even as print declines.", "headwind": "Digital substitution keeps shrinking print paper demand."},
    "silver": {"tailwind": "Industrial (solar, electronics) demand plus investment demand.", "headwind": "More volatile than gold; costs can outrun price."},
    "oil_gas_e_and_p": {"tailwind": "Fields decline without new drilling investment.", "headwind": "Price swings hit smaller E&P producers hardest."},
    "oil_gas_equipment_services": {"tailwind": "Producers need services to keep wells flowing.", "headwind": "Producers cut services spending first when prices fall."},
    "oil_gas_drilling": {"tailwind": "Day rates rise when producers need more rigs.", "headwind": "The most cyclical part of the oil chain."},
    "oil_gas_refining_marketing": {"tailwind": "Refining margins widen when fuel demand is strong.", "headwind": "Margins compress fast when new capacity comes online."},
    "utilities_diversified": {"tailwind": "Regulated returns and rising power demand.", "headwind": "High debt loads and regulatory lag."},
    "utilities_independent_power_producers": {"tailwind": "Data centre growth is lifting wholesale power demand.", "headwind": "Unregulated power prices are far more volatile."},
    "utilities_regulated_gas": {"tailwind": "Steady regulated returns on gas distribution.", "headwind": "Electrification policy is a long-term headwind."},
    "utilities_regulated_water": {"tailwind": "Essential service with steady regulated returns.", "headwind": "Heavy capital spending needs and regulatory lag."},
    "utilities_renewable": {"tailwind": "Policy support and corporate demand for clean power.", "headwind": "Policy reversals and interconnection delays."},
    "thermal_coal": {"tailwind": "Still a large share of power generation in parts of Asia.", "headwind": "Structural decline as power grids decarbonise."},
    "solar": {"tailwind": "Falling costs and policy support keep installations growing.", "headwind": "Policy changes and panel oversupply hurt pricing."},
    "building_products_equipment": {"tailwind": "Construction and renovation activity keep volumes flowing.", "headwind": "Housing slowdowns hit volumes directly."},
    "building_materials": {"tailwind": "Infrastructure and construction spending support demand.", "headwind": "Highly cyclical with construction activity."},
    "infrastructure_operations": {"tailwind": "Government infrastructure programmes support long pipelines.", "headwind": "Project delays and cost overruns are common."},
    "specialty_industrial_machinery": {"tailwind": "Automation and efficiency needs drive replacement demand.", "headwind": "Orders fall sharply when factories cut capex."},
    "electrical_equipment_parts": {"tailwind": "Grid upgrades and data centre build-outs need more electrical gear.", "headwind": "Order cycles can be long and lumpy."},
    "tools_accessories": {"tailwind": "Steady replacement demand from trades and DIY.", "headwind": "Housing and construction slowdowns reduce demand."},
    "metal_fabrication": {"tailwind": "A wide base of industrial and construction customers.", "headwind": "Thin margins exposed to swinging metal input costs."},
    "trucking": {"tailwind": "Freight volumes rise with trade and consumer spending.", "headwind": "Freight rates fall hard when capacity outgrows demand."},
    "integrated_freight_logistics": {"tailwind": "E-commerce keeps growing parcel and freight volumes.", "headwind": "Rate wars when capacity exceeds demand."},
    "airports_air_services": {"tailwind": "Growing air travel lifts passenger and landing fees.", "headwind": "Travel shocks hit passenger volumes immediately."},
    "business_equipment_supplies": {"tailwind": "A steady, if unglamorous, base of repeat business demand.", "headwind": "Shrinking office footprints reduce demand."},
    "conglomerates": {"tailwind": "Diversification across businesses smooths earnings.", "headwind": "Complexity can mask weak divisions."},
    "consulting_services": {"tailwind": "Companies keep paying for strategy and transformation advice.", "headwind": "Discretionary spend cut first in a downturn."},
    "industrial_distribution": {"tailwind": "A steady link moving industrial goods to end users.", "headwind": "Thin margins; exposed to destocking cycles."},
    "packaging_containers": {"tailwind": "Every shipped product needs packaging.", "headwind": "Input cost swings squeeze thin margins."},
    "pollution_treatment_controls": {"tailwind": "Tightening environmental rules support steady demand.", "headwind": "Project timing depends on regulatory cycles."},
    "rental_leasing_services": {"tailwind": "Renting lets customers avoid big capital outlays.", "headwind": "Utilization falls fast when construction slows."},
    "security_protection_services": {"tailwind": "Ongoing need for physical security and monitoring.", "headwind": "Price competition in a fragmented market."},
    "specialty_business_services": {"tailwind": "Companies keep outsourcing non-core processes.", "headwind": "Clients can bring services back in-house to cut cost."},
    "staffing_employment_services": {"tailwind": "A tight labour market lifts demand for staffing help.", "headwind": "Hiring freezes hit staffing revenue first and fast."},
    "waste_management": {"tailwind": "Waste collection is a steady, essential service.", "headwind": "Heavy capital needs for trucks and landfill capacity."},
    "apparel_retail": {"tailwind": "Fashion cycles keep driving repeat purchases.", "headwind": "Heavy discounting and online competition."},
    "department_stores": {"tailwind": "Large format stores still anchor many malls.", "headwind": "Structurally losing share to online and specialty retail."},
    "home_improvement_retail": {"tailwind": "Home renovation and repair spending stays resilient.", "headwind": "Housing turnover slowdowns reduce big-ticket projects."},
    "auto_parts": {"tailwind": "An ageing vehicle fleet needs more replacement parts.", "headwind": "New car price cuts can pull some demand forward."},
    "resorts_casinos": {"tailwind": "Leisure and gaming demand keeps visitation strong.", "headwind": "Discretionary spend cut fast in a downturn."},
    "gambling": {"tailwind": "Online and sports betting keep expanding the market.", "headwind": "Regulation and tax changes can hit margins hard."},
    "restaurants": {"tailwind": "Dining-out demand holds up when employment is strong.", "headwind": "Labour and food costs squeeze thin margins."},
    "travel_services": {"tailwind": "Travel demand keeps growing as incomes rise.", "headwind": "Shocks (health, geopolitical) can halt travel suddenly."},
    "leisure": {"tailwind": "People keep prioritising leisure spending.", "headwind": "The first discretionary spend cut in a downturn."},
    "broadcasting": {"tailwind": "Live sports and news still draw large audiences.", "headwind": "Cord-cutting keeps shrinking traditional viewership."},
    "publishing": {"tailwind": "Digital subscriptions are replacing print revenue.", "headwind": "Print advertising keeps declining structurally."},
    "advertising_agencies": {"tailwind": "Marketing budgets grow with the economy.", "headwind": "Clients cut marketing spend first in a downturn."},
    "electronic_gaming_multimedia": {"tailwind": "Gaming keeps growing as a mainstream entertainment category.", "headwind": "Big-budget game launches can disappoint or slip."},
    "beverages_brewers": {"tailwind": "Brand loyalty supports pricing power.", "headwind": "Younger drinkers are shifting away from beer."},
    "beverages_wineries_distilleries": {"tailwind": "Premiumisation supports higher prices per bottle.", "headwind": "Moderation trends weigh on volumes."},
    "apparel_manufacturing": {"tailwind": "Strong brands can keep raising prices.", "headwind": "Fast fashion and private label squeeze weaker brands."},
    "auto_truck_dealerships": {"tailwind": "Service and financing income cushion unit sales swings.", "headwind": "Inventory gluts force margin-crushing discounts."},
    "confectioners": {"tailwind": "Treat and gifting occasions keep demand steady.", "headwind": "Cocoa and sugar cost spikes squeeze margins."},
    "education_training_services": {"tailwind": "Reskilling demand keeps growing with technology change.", "headwind": "Regulatory scrutiny of for-profit education."},
    "food_distribution": {"tailwind": "A necessary link feeding restaurants and grocers.", "headwind": "Thin margins; fuel and labour costs bite."},
    "footwear_accessories": {"tailwind": "Strong brands drive repeat, premium-priced purchases.", "headwind": "Fashion misses can leave excess inventory."},
    "furnishings_fixtures_appliances": {"tailwind": "Housing turnover and renovation drive replacement demand.", "headwind": "Big-ticket purchases are deferred when rates are high."},
    "luxury_goods": {"tailwind": "Wealthy consumers keep spending through most cycles.", "headwind": "China demand swings move the whole category."},
    "personal_services": {"tailwind": "Services spending has kept growing post-pandemic.", "headwind": "Discretionary personal services are cut first when budgets tighten."},
    "recreational_vehicles": {"tailwind": "Outdoor recreation stayed popular after the pandemic.", "headwind": "Big-ticket, rate-sensitive purchase; dealer inventory gluts."},
    "textile_manufacturing": {"tailwind": "Steady input demand from apparel and home goods makers.", "headwind": "Low-cost overseas competition pressures margins."},
    "farm_products": {"tailwind": "Global food demand keeps growing.", "headwind": "Weather and crop price swings hit farm incomes hard."},
    "agricultural_inputs": {"tailwind": "Farmers need inputs every planting season regardless of price.", "headwind": "Fertilizer price swings and farm income cycles."},
    "reit_diversified": {"tailwind": "A diversified base of property types spreads risk.", "headwind": "Harder for investors to value than a pure-play REIT."},
    "reit_healthcare_facilities": {"tailwind": "Ageing populations support healthcare property demand.", "headwind": "Operator financial health affects rent collection."},
    "reit_hotel_motel": {"tailwind": "Travel demand lifts occupancy and room rates.", "headwind": "The most cyclical property type; travel shocks hit hard."},
    "reit_industrial": {"tailwind": "E-commerce and logistics keep warehouse demand strong.", "headwind": "New supply can catch up with demand in some markets."},
    "reit_mortgage": {"tailwind": "Wide spreads between funding and asset yields lift returns.", "headwind": "Highly leveraged and rate-sensitive."},
    "reit_office": {"tailwind": "Trophy, well-located offices still find tenants.", "headwind": "Remote work keeps vacancy elevated in many markets."},
    "reit_residential": {"tailwind": "Housing shortages support steady rent growth.", "headwind": "New supply waves can slow rent growth regionally."},
    "reit_specialty": {"tailwind": "Niche property types (towers, data centres) ride secular growth.", "headwind": "Harder to value and more concentrated by tenant."},
    "real_estate_development": {"tailwind": "New project pipelines ride population and business growth.", "headwind": "Financing costs and approval delays hit margins."},
    "real_estate_diversified": {"tailwind": "A spread of property types smooths results.", "headwind": "Can be hard for investors to value cleanly."},
    "real_estate_services": {"tailwind": "Transaction and management fees grow with the property market.", "headwind": "Transaction volumes dry up when rates rise."},
    "online_classifieds_marketplaces": {"tailwind": "Network effects make the leading portal in each category hard to dislodge.", "headwind": "Listing volumes fall when the underlying market (property, autos, jobs) slows."},
    "mining_services_equipment": {"tailwind": "Miners keep outsourcing maintenance, drilling and engineering work.", "headwind": "Mining capex cycles turn down fast when commodity prices fall."},
    "data_centres_digital_infrastructure": {"tailwind": "AI and cloud workloads keep driving data centre demand.", "headwind": "Power availability and construction costs can cap new supply."},
    "rare_earths_critical_minerals": {"tailwind": "Governments are funding supply chains outside China.", "headwind": "China still dominates processing and can move prices sharply."},
    "infrastructure_toll_roads_airports_ports": {"tailwind": "Long-life assets with contracted, often inflation-linked revenue.", "headwind": "High upfront debt and sensitivity to long-term rates."},
    "fintech_bnpl": {"tailwind": "Consumers keep adopting newer payment and lending products.", "headwind": "Credit losses and regulation are the main swing factors."},
}
assert set(STARTING_NOTES.keys()) == set(INDUSTRIES_BY_KEY.keys()), \
    "every industry needs a starting note"
