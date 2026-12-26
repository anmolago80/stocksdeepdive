"""
cyclical_gems_config.py - static configuration for TASK 116 ("Cyclical
gems" + freight cards, Director-directed, 26 Dec 2026).

Purpose (the Director's own item 1): find strong cyclical/commodity
businesses near the bottom of their cycle that will survive it and
recover strongly - a SEPARATE pipeline from "Temporary setback"
(temporary_setback.py/temp_setback_engine.py), never touching that
module's own six checks, and never touching Top 200's own rules,
scores, ranking or selection (top100_engine.py).

====================================================================
STEP 0 - WHO IS CYCLICAL (item 1)
====================================================================

Route A - industry membership. The Director named these sectors:
  "metals & mining (incl. gold, copper, iron ore, aluminium, steel,
  coal, uranium, lithium, rare earths), oil & gas (E&P, integrated,
  drilling, equipment & services, refining), chemicals and specialty
  chemicals, agricultural inputs/fertilisers, building materials,
  lumber & wood, marine shipping, trucking, railroads, integrated
  freight & logistics, airlines".

CYCLICAL_INDUSTRY_KEYS below lists the industries_config.py KEYS that
a company in one of those named sectors actually ends up classified
under by industries_engine.classify_industry() - NOT simply "every
industries_config entry whose name matches a word in the Director's
list", because TASK 107B's rebuild left some Yahoo industry NAMES
mapped twice (an old, pre-107B composite industry AND a new, more
granular 107B split both list the same yahoo_names string in their
own "yahoo_names" list) - industries_config.YAHOO_NAME_TO_INDUSTRY is
a dict comprehension built by iterating industries_config.INDUSTRIES
in order, so for any Yahoo name listed on two industries, the one that
appears LATER in that file's own INDUSTRIES list is the one a company
with that exact Yahoo industry string is actually classified under
today - the earlier one is "dead" for that string (it only still
fires for OTHER yahoo_names on its own list that nothing newer
overrides). This module's own test (test_director_task116_cyclical_
gems.py's own "cyclical key sanity" test) asserts every key below is
real (industries_config.INDUSTRIES_BY_KEY) and, for every Director-
named Yahoo industry string this module could find, that YAHOO_NAME_
TO_INDUSTRY actually resolves it to a key in this set - so a future
industries_config change that silently re-routes one of these names
to a new key fails loudly here instead of quietly dropping a sector
out of Cyclical gems.

Verified industry-key mapping (industries_config.py, read fresh,
25 Dec 2026's TASK 107B state):

  Metals & mining:
    "Gold"                              -> gold_miners
    "Copper"                            -> copper_miners
    "Other Industrial Metals & Mining"  -> diversified_miners (this is
         also how Yahoo files iron ore majors - BHP/RIO/VALE - there
         is no separate "Iron Ore" Yahoo industry string)
    "Steel"                             -> steel
    "Uranium"                           -> uranium
    (no Yahoo name)                     -> lithium_batteries (fixed
         ticker list only - industries_config.INDUSTRY_FIXED_TICKERS)
    (no Yahoo name)                     -> rare_earths_critical_minerals
         (fixed ticker list only)
    "Coking Coal"                       -> coking_coal
    "Thermal Coal"                      -> thermal_coal
    ALUMINIUM: CLOSED (TASK 119, Director-directed, urgent, 26 Dec
         2026) - industries_config.py now has its own dedicated
         "aluminium" industry ("Aluminium", group "resources") mapped
         from Yahoo's own "Aluminum" industry string, so Alcoa/AA,
         South32/S32.AX and every other aluminium producer no longer
         falls through to diversified_miners' iron-ore-flavoured
         "Other Industrial Metals & Mining" bucket. This was previously
         LEFT OUT (see TASK 116's own original handback) because no
         such mapping existed yet - that gap is now closed.
    "other_precious_metals_mining" (Yahoo "Other Precious Metals &
         Mining" - silver/platinum/palladium miners) is DELIBERATELY
         EXCLUDED - the Director's own list names gold, copper, iron
         ore, aluminium, steel, coal, uranium, lithium, rare earths
         and nothing else metals-adjacent; silver/PGM miners are
         economically similar but not named, so this module follows
         the Director's list literally rather than extending it by
         inference. Flagged for Director review.

  Oil & gas (E&P, integrated, drilling, equipment & services,
  refining - Midstream is NOT in the Director's list and is correctly
  excluded, see below):
    "Oil & Gas E&P"                     -> oil_gas_e_and_p (the newer,
         107B-added single-name industry OVERRIDES the older
         "oil_gas_producers" composite for this exact string)
    "Oil & Gas Integrated"              -> oil_gas_producers (no 107B
         override exists for this string, so the older composite
         industry still wins here - oil_gas_producers must stay in
         this set purely to catch Integrated majors, even though its
         OWN E&P half of its yahoo_names list is dead)
    "Oil & Gas Drilling"                -> oil_gas_drilling (overrides
         the older "pipelines_energy_services" composite)
    "Oil & Gas Equipment & Services"    -> oil_gas_equipment_services
         (overrides "pipelines_energy_services")
    "Oil & Gas Refining & Marketing"    -> oil_gas_refining_marketing
         (overrides "pipelines_energy_services")
    "Oil & Gas Midstream" stays on "pipelines_energy_services" (its
         only remaining, un-overridden yahoo_name) - pipelines_energy_
         services is DELIBERATELY EXCLUDED from this set: with
         Drilling/Equipment & Services/Refining all carved away to
         their own newer keys above, "pipelines_energy_services" only
         still classifies Midstream companies today, and Midstream is
         not one of the five oil & gas sub-sectors the Director named.

  Chemicals and specialty chemicals:
    "Chemicals"                         -> chemicals (its own
         "Specialty Chemicals" yahoo_name is dead - overridden below)
    "Specialty Chemicals"               -> specialty_chemicals (the
         newer 107B single-name industry)

  Agricultural inputs/fertilisers:
    "Agricultural Inputs"               -> agricultural_inputs

  Building materials:
    "Building Materials"                -> building_materials (the
         newer 107B single-name industry overrides the older
         "construction_engineering" composite for this exact string -
         construction_engineering is correctly EXCLUDED here: it is a
         broader Engineering & Construction/Building Products bucket,
         not "building materials" specifically)

  Lumber & wood:
    "Lumber & Wood Production"          -> lumber_wood_production

  Marine shipping:
    "Marine Shipping"                   -> shipping (also reachable via
         the "shipping" fixed-ticker supplement for tanker/gas-carrier
         owners Yahoo misfiles under Oil & Gas Midstream - same key
         either route)

  Trucking:
    "Trucking"                          -> trucking (the newer 107B
         single-name industry overrides the older "transport" composite
         for this exact string)

  Railroads:
    "Railroads"                         -> transport (no 107B override
         exists for "Railroads" - and, verified directly against
         industries_config.YAHOO_NAME_TO_INDUSTRY rather than assumed,
         "transport" is NOT a mixed bucket today: "Airports & Air
         Services" has its OWN later-in-the-file 107B override key,
         "airports_air_services" - a distinct industry this module
         deliberately does NOT include, since airports/air services is
         not one of the Director's named cyclical sectors. So
         "transport" cleanly means "Railroads" only, no judgment call
         needed here.

  Integrated freight & logistics:
    "Integrated Freight & Logistics"    -> integrated_freight_logistics
         (the newer 107B single-name industry overrides "transport" for
         this exact string)

  Airlines:
    "Airlines"                          -> airlines

Route B - high commodity exposure (the Director's "OR rated 'high' on
any commodity in 105E's exposure layers"): commodities_engine.
resolve_exposure(key) combines NAMED_EXPOSURE and INDUSTRY_EXPOSURE
(commodities_config.py) into one {"helps": [...], "hurts": [...]}
per commodity. JUDGMENT CALL (flagged for Director review): this
module checks BOTH "helps" and "hurts" at level=="high", for every
commodity, not "helps" only - the Director's own wording ("rated
'high' on any commodity") doesn't distinguish side, and since every
Director-named cyclical sector is ALSO reachable via Route A above
(a "helps"-high producer is normally already in one of the industry
keys above; a "hurts"-high consumer like an airline on oil or a
trucker on diesel is normally already "airlines"/"trucking" via Route
A too), the practical, NEW effect of Route B is narrow: it catches a
company NAMED in commodities_config.NAMED_EXPOSURE at "high" level
whose own Yahoo industry string doesn't map to any key above (e.g. a
miner Yahoo files under a generic/unusual industry name) - exactly the
"catch a company that fails Route A but is still obviously cyclical"
safety net the Director's spec describes. Checking both sides is the
more INCLUSIVE reading; given "high" is already a strict bar (>30% of
revenue/cost, commodities_config.py's own rubric), the risk of a
false positive this way is low and the cost of a false negative (a
commodity-levered company slipping through to Temporary setback
instead of Cyclical gems) seems worse for this feature's purpose.

====================================================================
STEP 1 - SIX CHECKS (item 2) - thresholds, one place
====================================================================
"""

import industries_config as ic

CYCLICAL_INDUSTRY_KEYS = frozenset({
    # Metals & mining
    "gold_miners", "copper_miners", "diversified_miners", "steel", "uranium",
    "lithium_batteries", "rare_earths_critical_minerals", "coking_coal", "thermal_coal",
    # Aluminium (TASK 119, Director-directed, 26 Dec 2026 - closes the
    # gap this module's own docstring used to flag as "LEFT OUT")
    "aluminium",
    # Oil & gas (E&P, integrated, drilling, equipment & services, refining - NOT midstream)
    "oil_gas_producers", "oil_gas_e_and_p", "oil_gas_drilling",
    "oil_gas_equipment_services", "oil_gas_refining_marketing",
    # Chemicals and specialty chemicals
    "chemicals", "specialty_chemicals",
    # Agricultural inputs/fertilisers
    "agricultural_inputs",
    # Building materials
    "building_materials",
    # Lumber and wood
    "lumber_wood_production",
    # Marine shipping
    "shipping",
    # Trucking
    "trucking",
    # Railroads only - "Airports & Air Services" has its own distinct
    # key (airports_air_services) and is deliberately excluded, since
    # airports/air services is not one of the Director's named
    # cyclical sectors - see module docstring for the verified mapping.
    "transport",
    # Integrated freight and logistics
    "integrated_freight_logistics",
    # Airlines
    "airlines",
})
# Self-check: every key above must be a real industries_config key -
# a typo here must fail loudly (an import-time AssertionError), never
# silently classify zero companies as cyclical.
assert CYCLICAL_INDUSTRY_KEYS <= set(ic.INDUSTRIES_BY_KEY.keys()), \
    "cyclical_gems_config.CYCLICAL_INDUSTRY_KEYS contains an unknown industries_config key"

# TASK 119 (Director-directed, urgent, 26 Dec 2026, item 5) - the exact
# same comment-labeled groupings CYCLICAL_INDUSTRY_KEYS already
# documents above, built into a queryable dict so cyclical_gems_engine.
# peer_median_operating_margin()'s own "widen to the related cyclical
# group when the narrow industry has fewer than 5 size-qualifying
# peers" rule can look one up without drifting from CYCLICAL_INDUSTRY_
# KEYS's own comments (changing a comment above without also changing
# this dict is caught by the self-check assertions just below).
CYCLICAL_GROUPS = {
    "metals_mining": ("gold_miners", "copper_miners", "diversified_miners", "steel", "uranium",
                       "lithium_batteries", "rare_earths_critical_minerals", "coking_coal", "thermal_coal",
                       "aluminium"),
    "oil_gas": ("oil_gas_producers", "oil_gas_e_and_p", "oil_gas_drilling",
                "oil_gas_equipment_services", "oil_gas_refining_marketing"),
    "chemicals": ("chemicals", "specialty_chemicals"),
    "agricultural_inputs": ("agricultural_inputs",),
    "building_materials": ("building_materials",),
    "lumber_wood": ("lumber_wood_production",),
    "shipping": ("shipping",),
    "trucking": ("trucking",),
    "railroads": ("transport",),
    "freight_logistics": ("integrated_freight_logistics",),
    "airlines": ("airlines",),
}
CYCLICAL_GROUP_LABELS = {
    "metals_mining": "metals & mining", "oil_gas": "oil & gas", "chemicals": "chemicals",
    "agricultural_inputs": "agricultural inputs", "building_materials": "building materials",
    "lumber_wood": "lumber & wood", "shipping": "marine shipping", "trucking": "trucking",
    "railroads": "railroads", "freight_logistics": "integrated freight & logistics", "airlines": "airlines",
}
CYCLICAL_GROUP_BY_INDUSTRY_KEY = {
    key: group for group, keys in CYCLICAL_GROUPS.items() for key in keys
}
# Self-check: every CYCLICAL_INDUSTRY_KEYS member must belong to
# exactly one named group, and every group must have a label - a typo
# here must fail loudly, same as the CYCLICAL_INDUSTRY_KEYS check above.
assert set(CYCLICAL_GROUP_BY_INDUSTRY_KEY.keys()) == set(CYCLICAL_INDUSTRY_KEYS), \
    "cyclical_gems_config.CYCLICAL_GROUPS does not exactly cover CYCLICAL_INDUSTRY_KEYS"
assert set(CYCLICAL_GROUPS.keys()) == set(CYCLICAL_GROUP_LABELS.keys()), \
    "cyclical_gems_config.CYCLICAL_GROUP_LABELS does not exactly cover CYCLICAL_GROUPS"

# Yahoo industry names left deliberately OUT despite being Director-named
# or Director-adjacent - documented here (not just in the docstring above)
# so a test can assert on this list directly.
OTHER_PRECIOUS_METALS_LEFT_OUT_REASON = (
    "silver/platinum/palladium miners (industries_config key "
    "'other_precious_metals_mining') are not in the Director's own named list "
    "(gold, copper, iron ore, aluminium, steel, coal, uranium, lithium, rare "
    "earths) - left out per a literal reading rather than extended by inference. "
    "Flagged for Director review."
)
MIDSTREAM_LEFT_OUT_REASON = (
    "industries_config key 'pipelines_energy_services' only still classifies "
    "Oil & Gas Midstream companies today (its Drilling/Equipment & Services/"
    "Refining & Marketing yahoo_names are all overridden by newer, single-name "
    "TASK 107B industries) - Midstream is not one of the five oil & gas "
    "sub-sectors (E&P, integrated, drilling, equipment & services, refining) "
    "the Director named, so this key is correctly excluded."
)

# High-exposure route: check both sides, "high" level only (see module
# docstring's Route B section for the full reasoning).
HIGH_EXPOSURE_SIDES = ("helps", "hurts")
HIGH_EXPOSURE_LEVEL = "high"


# --------------------------------------------------------------------
# Step 1 thresholds - every number the Director's spec gives, one place.
# --------------------------------------------------------------------

# Check 1 - near the cycle low.
PRICE_FALL_MIN_PCT = 30.0          # >= 30% below the 3-year high
DRIVER_RANGE_BOTTOM_PCT = 0.40     # bottom 40% of the 10-year range (commodity
                                    # driver, or BDRY/BWET for dry/tanker shipping)

# Check 2 - low-cost producer.
# "operating income >= 0 (or within -2% margin of break-even)" - a small
# operating LOSS is tolerated up to this margin before failing outright.
BREAK_EVEN_MARGIN_TOLERANCE_PCT = -2.0

# Check 3 - strong balance sheet.
NET_DEBT_TO_5Y_AVG_EBITDA_MAX = 2.0
INTEREST_COVER_MIN = 4.0
BALANCE_SHEET_EBITDA_LOOKBACK_YEARS = 5

# Check 4 - cash across the cycle.
FCF_POSITIVE_YEARS_MIN = 3         # of the last 5 fiscal years
FCF_LOOKBACK_YEARS = 5
AVG_RETURN_ON_CAPITAL_MIN_PCT = 8.0
ROC_LOOKBACK_YEARS = 5

# Check 5 - size.
MARKET_VALUE_MIN_USD = 1_000_000_000

# TASK 119 (Director-directed, urgent, 26 Dec 2026, item 5) - check 2's
# own peer set: a peer must be at least MARKET_VALUE_MIN_USD (the SAME
# >=US$1bn size rule check 5/check_size() already uses) to count toward
# the industry peer median operating margin (otherwise tiny, often
# loss-making explorers/juniors drag the median down well below what a
# genuinely large, established competitor is actually posting). If the
# narrow industry has fewer than this many size-qualifying peers, the
# peer set widens to the whole related cyclical group (CYCLICAL_GROUPS
# above) - still size-filtered the same way.
MIN_SIZE_QUALIFYING_PEERS = 5

# Check 6 - high operating leverage.
INCREMENTAL_MARGIN_MIN_PCT = 30.0
INCREMENTAL_MARGIN_MULTIPLE_OF_AVG_MIN = 1.5
OPERATING_LEVERAGE_LOOKBACK_YEARS = 5

# --------------------------------------------------------------------
# Step 2 - ranking.
# --------------------------------------------------------------------
RANK_TOP_N = 20

# --------------------------------------------------------------------
# Step 3 - AI (Opus, overnight batch). Switch default OFF, $2/month cap -
# the Director's own exact numbers.
# --------------------------------------------------------------------
CYCLICAL_GEMS_MONTHLY_CAP_USD = 2.00
# Refresh triggers (item 4's own "new passer, new results, a further 10%
# fall, or 30 days old"):
AI_REFRESH_FURTHER_FALL_PCT = 10.0
AI_REFRESH_SAFETY_NET_DAYS = 30
AI_REFRESH_RELIST_AFTER_DAYS = 30  # "new passer" = first pass, or a pass
                                    # again after this many+ days away

# --------------------------------------------------------------------
# Colours (item 5) - computed by CODE, never by the AI.
# --------------------------------------------------------------------
COLOR_GREEN = "green"          # "Big opportunity"
COLOR_LIGHT_GREEN = "light_green"  # "Opportunity"
COLOR_AMBER = "amber"          # "Watch"
COLOR_RED = "red"              # "Probably structural"
COLOR_SORT_ORDER = {COLOR_GREEN: 0, COLOR_LIGHT_GREEN: 1, COLOR_AMBER: 2, COLOR_RED: 3}
GREEN_DRIVER_RANGE_PCT = 0.25   # bottom 25% of range (or deep bear phase)

VERDICT_CYCLICAL = "cyclical"
VERDICT_STRUCTURAL = "structural"
VERDICT_UNCLEAR = "unclear"
VERDICTS = (VERDICT_CYCLICAL, VERDICT_STRUCTURAL, VERDICT_UNCLEAR)
CONFIDENCE_HIGH = "high"
CONFIDENCE_MEDIUM = "medium"
CONFIDENCE_LOW = "low"
CONFIDENCES = (CONFIDENCE_HIGH, CONFIDENCE_MEDIUM, CONFIDENCE_LOW)

# --------------------------------------------------------------------
# Item 7 - Top 200 card-line failed-check reasons, in CHECK_ORDER's own
# first-failure-wins order.
# --------------------------------------------------------------------
CHECK_ORDER = (
    "cycle_low", "low_cost_producer", "strong_balance_sheet",
    "cash_across_cycle", "size", "operating_leverage",
)

# TASK 119 (Director-directed, urgent, 26 Dec 2026, item 3): checks 2-4
# - the ones that read fundamentals_data via cyclical_gems_engine.
# check()'s own as_of_bundle - as opposed to "cycle_low" (price-only),
# "size" (market cap from `info`, not a statement), and
# "operating_leverage" (already has its own "not measurable" neutral
# state for missing data). The admin "as of" test panel uses this list
# to show "no financial statements on file for this date" instead of a
# plain fail for exactly these three when check()'s own "no_statements_
# as_of" flag is set.
STATEMENT_DEPENDENT_CHECKS = ("low_cost_producer", "strong_balance_sheet", "cash_across_cycle")
CARD_LINE_FAIL_REASON = {
    "cycle_low": "not at a cycle low",
    "low_cost_producer": "costs above peers",
    "strong_balance_sheet": "balance sheet too weak",
    "cash_across_cycle": "cash flow inconsistent across the cycle",
    "size": "too small",
    # "operating_leverage" is neutral/not a hard fail (item 2's own "not
    # measurable (not a fail; counts as neutral)" rule) - a ticker that
    # passes checks 1-5 but isn't in today's top 20 gets this reason
    # instead, per item 7's own example wording.
}
CARD_LINE_NOT_IN_TOP20_REASON = "not in today's top 20"
