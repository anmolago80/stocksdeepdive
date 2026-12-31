"""Español instruction, Part 1 - the one i18n module the whole site routes
through for short, static UI chrome strings.

Architecture (per the instruction): two dicts, EN and ES, and a single
t(key, lang, **fmt) lookup. EN values are the site's current literal
strings, copied here as-is - every call site that used to hard-code one
of these strings now calls t("some.key", lang) instead, so passing
lang="en" (or any lang when the ES translation is missing) renders
BYTE-IDENTICAL to the untouched site. Only pass **fmt when the string
has {placeholders}; t() calls .format(**fmt) on the resolved string.

Longer, stand-alone documents (the two standing disclaimers, and later
the /es/ static pages from Part 2) are deliberately NOT duplicated into
the EN dict below - duplicating a paragraph-long constant here would
create a second copy that can drift from the real source (blog_render.
DISCLAIMER, app.py's _render_footer() text) without anyone noticing.
Instead this module holds only the ES *translation* of each as its own
named constant, and the call site picks between "its own existing EN
constant, untouched" and "this module's ES sibling" based on lang - see
DISCLAIMER_ES / FOOTER_DISCLAIMER_FACTUAL_ES / FOOTER_DISCLAIMER_GENERAL_ES
below and their call sites in blog_render.py / app.py.

Coverage in this pass (Part 1) - see the deployment report for the full
per-page breakdown: header nav labels, search box, the EN/ES picker
itself, the account-bar Sign In/Sign out/Subscribe labels,
paywall_engine.render_gate()'s fixed chrome (not each call site's own
feature_label/teaser text), and both standing disclaimers. Explicitly
NOT yet covered (falls back to English via t()'s EN default, or is simply
not yet lang-aware at all): the email sign-in popover's internal copy,
Scanner/Comparison/Portfolio page-specific chrome, alert/email-hook/
follow-control detail text, ai_gate quota messages, and per-gate-call-site
feature_label/teaser strings.

Cleanup round: the "toggle.simple"/"toggle.full" keys (for the Simple|
Full view toggle) were removed here when that feature was removed from
the site - see claude_instruction_cleanup_round.md, Part 1.

Cleanup round, Part 3 (finishing the Español work): added the "dd.*"
(verdict line, anchor chips, KPI tile labels, gauge titles), "hook.*"
(the signed-out email-capture box under the verdict line), "gate.*"
additions (the Deep Dive/Research paywall gate's own feature_label/
teaser copy - previously deliberately left untranslated per this
docstring's older gap list), and "aigate.*" (the Ask-AI quota/sign-in
messages) key families. Deliberately still NOT covered in this pass
(documented gaps, same convention as the list above): the engine-
computed status words that fill in these templates (quality_label,
psychology_sentiment, discovery_label, moat_band_label, valuation,
SIGNAL_THRESHOLDS-derived words like STRONG/FAIR/WEAK/UNDERVALUED) -
those are literal string values baked into deep_dive_engine's own
return dict, not UI chrome, and translating them would mean either
touching the scoring engines (explicitly out of scope) or hand-
maintaining a second parallel mapping of engine output strings, which
risks silently drifting out of sync; the "Value Score"/"Long Score"
score NAMES themselves as they appear inside chart titles and axis
labels (contribution charts, score-history chart) - only the top-of-
page KPI tile labels for these are translated; the Scanner/Comparison
page's own render_gate call (page_label is "Scanner"/"Comparison") -
same "not yet lang-aware" bucket as the rest of those two pages.

Español completion, Part 1b: the email sign-in popover's own internal
copy (paywall_engine._render_signin_control) and the plain-string
messages returned by email_auth.send_code()/verify_code() - both
previously flagged as explicit gaps above - are now covered via the
"signin.*"/"email_auth.*" key families. The Scanner/Comparison
render_gate() call's own feature_label/teaser is now covered too, via
"gate.results_full_label"/"gate.results_teaser" (page_label itself
stays untranslated - see that call site's own comment).
"""

EN = {
    # Part 5 (site-wide slim nav): shortened for the persistent nav row -
    # these keys are used ONLY in the nav row/popover (_render_app_nav_items,
    # app.py), never elsewhere, so shortening them in place is safe. Full
    # descriptive names live on each page's own header/section instead.
    "nav.deep_dive": "Deep Dive",
    "nav.research": "Research",
    "nav.comparison": "Compare",
    "nav.scanner": "Scanner",
    # 3rd Amendment to Part 5: "Calendar" -> "Results Calendar" (the
    # amendment's own verbatim item name, "\U0001F4C5 Results Calendar").
    # Safe to rename in place per this block's own comment above (nav-only,
    # never read elsewhere) - grepped to confirm before changing.
    "nav.calendar": "Results Calendar",
    "nav.portfolio": "Portfolio",
    # Part 18: Tools gets its own primary-row tab, between Portfolio and
    # Blog - short label per the spec ("so the row doesn't crowd"). Never
    # also listed in the More panel (that stays Calendar/Track record/
    # Methodology/About only, per the 3rd Amendment to Part 5).
    "nav.tools": "\U0001F4B0 Money Tools",
    "nav.blog": "Blog",
    "nav.more": "More",
    "nav.methodology": "Methodology",
    "nav.about": "About",
    "nav.track_record": "Track record",
    # Owner review round fix #8: the mobile bottom bar's own icon-above-
    # label items need a bare "Tools" (the icon is drawn separately above
    # it) - nav.tools above already bakes the money-bag emoji into the
    # same string, which would double up with the bar's own icon glyph.
    "nav.mobile_tools_label": "Tools",
    # 3rd Amendment to Part 5: one-line descriptions for the "More ▾"
    # dropdown's four icon+name+description items - same nav-only scope as
    # every other key in this block.
    "nav.more_calendar_desc": "Who reports this week, with before/after score moves.",
    "nav.more_track_record_desc": "Dated receipts: what the site computed for each stock, and when.",
    "nav.more_methodology_desc": "How every score and estimate is calculated, input by input.",
    "nav.more_about_desc": "Who builds this and why it's free.",
    # Owner review round fix #8: the mobile bottom bar's "More" sheet also
    # holds Research/Compare/Blog (desktop keeps those as their own primary
    # tabs, but the bottom bar only has room for 5 icons) - same short
    # icon+name+description card as the four items above, so these three
    # need the same one-line-description treatment.
    "nav.more_research_desc": "One company at a time, the full thesis and verdict written out.",
    "nav.more_comparison_desc": "Two or more tickers, lined up on identical calculations.",
    "nav.more_blog_desc": "Write-ups on individual stocks and how the models work.",
    # Mobile-nav fix (26 Sep 2026, owner-reported): Top 100's own sheet
    # entry description - same one-line-description treatment as the
    # three above, since Top 100 is a primary desktop tab with no
    # existing "More"-panel copy of its own to reuse.
    "nav.more_top100_desc": "Two hundred companies, selected by value and ranked by Claude's analysis.",
    "nav.more_commodities_desc": "Prices, drivers and who it helps or hurts, for 12 key commodities.",

    "header.tagline": "Research any stock in seconds.",
    "header.search_placeholder": (
        "Input your stock ticker (e.g. CSL.AX or AAPL, or CSL.AX BHP.AX to compare)"
    ),
    "header.search_button": "Search",
    "header.search_caption": (
        "One ticker = Deep Dive. Two or more (comma or space separated) = "
        "side-by-side Comparison. ASX (e.g. CSL.AX) and US (e.g. AAPL) "
        "tickers can be mixed freely."
    ),

    "lang.en": "EN",
    "lang.es": "ES",

    "account.sign_in": "Sign In",
    "account.sign_out": "Sign out",
    "account.subscribe": "Subscribe",

    # SECTION B, COMMIT B1 of instruction_top200_amendments_and_
    # currency_view.md (5 Oct 2026): the home-currency account-bar
    # control's own strings.
    "account.home_currency_set": "Home currency: {currency}",
    "account.home_currency_unset": "Home currency: choose",
    "account.home_currency_caption": (
        "The currency you invest from. Saved to your account and used "
        "across the site."
    ),
    "account.home_currency_label": "Home currency",
    "account.home_currency_placeholder": "Choose a currency",

    "gate.not_configured": (
        "\U0001F512 Subscriptions aren't fully set up yet - {feature_label} "
        "will unlock here once they are. Check back soon."
    ),
    "gate.locked_title": "\U0001F512 Subscribe to unlock {feature_label}",
    "gate.subscribe_cta": "Subscribe to continue browsing",
    "gate.checkout_error": (
        "Couldn't reach the subscription system just now - please try "
        "again in a moment."
    ),
    "gate.signed_in_as": "Signed in as {email}.",
    "gate.google_signin": "Sign in with Google to continue",

    # Cleanup round, Part 3: the Deep Dive/Research render_gate() call
    # sites' own feature_label/teaser copy (previously a documented gap -
    # see render_gate's own docstring).
    "gate.dd_full_breakdown_label": "the full Deep Dive breakdown",
    "gate.dd_full_breakdown_teaser": (
        "Quality, Psychology, Discovery, and Trade Setup scores - the "
        "full factor breakdown behind the {score_word} above."
    ),
    "gate.dd_reverse_dcf_label": "What the price implies - reverse DCF",
    "gate.dd_reverse_dcf_teaser": (
        "The FCF growth rate the market is currently pricing in for this "
        "stock, alongside the growth rate the model itself assumed."
    ),
    "gate.rc_potential_label": "Company Potential - your own research notes",
    "gate.rc_potential_teaser": (
        "The author's Low/Medium/High ratings and full written analysis "
        "for every covered company."
    ),

    # Cleanup round, Part 3: verdict line + anchor chips
    # (_render_dd_verdict_and_chips) and the Deep Dive's top KPI tiles +
    # gauge titles.
    "dd.verdict.base": (
        "Model estimate {iv} {ccy} vs price {price} {ccy} "
        "({mos} margin of safety)"
    ),
    "dd.verdict.growth_suffix": (
        " — the market is pricing in {implied} growth; the model "
        "assumes {model}."
    ),
    "dd.verdict.plain_suffix": ".",
    "dd.verdict.default_note": (
        "Rests on a default/estimated input where a reported figure "
        "wasn't available - see the notes below."
    ),

    # Audit fixes Commit 4 (30 Sep 2026, owner-directed): dual-class
    # share-count override - see share_class_engine.whole_company_
    # shares()'s own docstring. Shown either way: an applied override
    # (per-share figures use a whole-company count above plain
    # sharesOutstanding) or a candidate found but rejected (ratio above
    # the sanity ceiling, or uncorroborated).
    "dd.share_count_flagged": (
        "Note: this is a dual-class company - the DCF and per-share "
        "figures use a whole-company share count, not just this listing's "
        "own sharesOutstanding."
    ),
    "dd.share_count_rejected": (
        "Note: a possible dual-class share count was found but not used "
        "({reason}) - figures use this listing's own sharesOutstanding."
    ),
    "dd.market_cap_missing": (
        "Note: market cap unavailable - micro-cap premium assumed for "
        "the discount rate."
    ),

    # Financials mode (owner-directed, 2 Oct 2026, VERSION A): shown
    # whenever this ticker is a bank/insurer (financials_classifier.
    # is_financials()) and the DCF ran on net income instead of free
    # cash flow - see fcf_valuation_engine.normalized_base_and_series()'s
    # own docstring. dd.financials_mode_retention is a SEPARATE,
    # optional second line (display only, never affects the DCF's own
    # math) - {g}/{roe} are already-formatted percentage strings (one
    # decimal place, no "%" in the format string itself, same
    # convention as dd.discount_breakdown above); {pct} is a whole-
    # number percentage.
    "dd.financials_mode": (
        "Financials mode: net income used in place of free cash flow "
        "(premium/float/deposit flows are not shareholder cash)."
    ),
    "dd.financials_mode_retention": (
        "Retains ~{pct}% of earnings to fund {g}% growth at {roe}% ROE."
    ),
    # Commit 4 of instruction_financials_income_store_and_top200_
    # guard.md (4 Oct 2026, Director-directed): shown next to the
    # Intrinsic Value figure only for a financials-mode ticker, switch
    # ON, whose DCF still ended up on the OCF path (no stored/fetched
    # income series, or fewer than two positive net-income years) - the
    # value itself is never withheld, this just discloses its basis.
    "dd.financials_fallback_caption": (
        "fallback: cash-flow basis - float not removed"
    ),

    # Step 1d (owner-directed, 30 Sep 2026; governor REVISED 30 Sep 2026
    # 20:55 AEST - the tier ceiling alone now governs this tier, same as
    # a genuine LTG value, so the separate Cap1y governor/history-
    # corroboration branch were removed from estimate_growth()):
    # growth-source labels for the "analyst_1y" source (fcf_valuation_
    # engine.estimate_growth()'s next-year-analyst tier, still a
    # distinct source from plain "analyst" so the label still names the
    # shorter horizon) - embedded inline in the existing "growth source:
    # X" caption, e.g. "growth source: Yahoo analyst (next year,
    # capped)". "Capped" shown only when growth_governor == "Cap" (the
    # plain tier ceiling actually bound); the plain (uncapped) variant
    # otherwise.
    "dd.growth_source_analyst_1y": "Yahoo analyst (next year)",
    "dd.growth_source_analyst_1y_capped": "Yahoo analyst (next year, capped)",
    # Growth 1y-blend fix (owner-directed, 1 Oct 2026 20:37 AEST, KNSL/
    # Kinsale Capital live case): a bare next-year consensus is cycle-
    # dominated, so it's now blended with FCF history when enough
    # exists - see fcf_valuation_engine.estimate_growth()'s own
    # docstring. {consensus}/{history} are already-formatted percentage
    # strings (one decimal place), interpolated by app.py's own Deep
    # Dive caption.
    "dd.growth_source_analyst_1y_blend": (
        "Analyst next-year consensus ({consensus}%) blended with FCF "
        "history ({history}%, capped at tier ceiling)"
    ),

    # TASK 136 (Director-directed, owner-approved, 31 Dec 2026) -
    # Japan note: for a .T ticker where Yahoo genuinely has no analyst
    # growth estimate at all (yahoo_estimate_status == "no_coverage",
    # never "fetch_failed"/"non_positive" - see nightly_scan.py's own
    # "Yahoo Estimate Status" row field), shown as a tooltip/icon on
    # the Scanner row and a caption next to Fair Value on Deep Dive.
    "scanner.japan_no_analyst_estimate_note": (
        "No analyst estimates for most Japanese companies - fair "
        "value uses past growth and is less reliable."
    ),

    # Push 2 (owner-directed, 30 Sep 2026): the Deep Dive discount
    # caption used to just name a step-table tier ("discount tier: mid-
    # cap (US$10B-50B)") with no visible breakdown - now that the size
    # premium is a continuous interpolation (capm_engine.py's
    # SIZE_PREMIUM_ANCHORS_USD), showing the risk-free/premium split is
    # what lets a reader see WHY two similarly-sized companies get
    # slightly different discount rates (their risk-free currencies
    # differ) and WHY the premium itself isn't a round tier number any
    # more. {rate}/{rf}/{premium} are percentages (no "%" in the format
    # string - the caller appends it); {rf_note} is one of the three
    # keys just below (RBA live / live / fallback); {band}/{cap} are the
    # size-premium band label and the USD-converted market cap string
    # (e.g. "small-cap (US$300M-2B)", "US$0.9B").
    "dd.discount_breakdown": (
        "Discount {rate}% = {rf}% risk-free ({rf_note}) + {premium}% "
        "size premium ({band}, {cap})"
    ),
    "dd.risk_free_note_rba_live": "RBA live",
    "dd.risk_free_note_live": "live",
    "dd.risk_free_note_fallback": "fallback",

    # Step 4 (owner-directed, 30 Sep 2026, KO fix): shown when fcf_
    # valuation_engine.normalized_base_and_series()'s distorted-year
    # mechanism actually fired (a genuine one-off cash distortion, e.g.
    # an earn-out payment or a tax settlement, spanning one or two of
    # the most recent reported years) - see that function's own
    # docstring. {years} is one of the two labels just below; {normalised}/
    # {raw} are per-share dollar figures (no "$" in the format string
    # itself - see how this is called for why).
    "dd.fcf_oneoff_years_one": "the most recent reported year",
    "dd.fcf_oneoff_years_multi": "the last {n} reported years",
    "dd.fcf_oneoff_normalized": (
        "FCF base normalised - operating cash flow in {years} distorted "
        "by one-off items; base ${normalised}/share vs raw ${raw}/share."
    ),
    # Step 4 uplift safety valve (2 Oct 2026, owner decision): appended
    # to the caption above whenever the substituted base got capped -
    # see normalized_base_and_series()'s own docstring.
    "dd.fcf_oneoff_capped_suffix": "(capped at 3x the raw figure - a larger gap looks like a cycle, not a one-off)",

    # Commit 2 (27 Sep 2026, owner-reported): shown instead of the
    # "check the ticker symbol" error + "Did you mean" chips when the
    # live price-history fetch itself failed (rate-limited or a
    # network problem) rather than the ticker genuinely having no
    # data - see deep_dive_engine.analyze()'s own error_kind docstring.
    "dd.error_fetch_failed": (
        "Market data is temporarily unavailable - please try again shortly."
    ),

    "dd.chip.reverse_dcf": "Reverse DCF",
    "dd.chip.moat": "Moat",
    "dd.chip.moat_scored": "Moat {score}",
    "dd.chip.ask_ai": "Ask AI",
    "dd.chip.insider": "Insider filings",
    "dd.chip.dividends": "Dividends",
    "dd.chip.financials": "10-yr financials",
    "dd.chip.peers": "Peers",
    # Deep Dive first-screen instruction, Part 2: shown once, right under
    # the now-clickable chip row, so a visitor knows the chips are jump
    # links to the full analysis below rather than just decoration.
    "dd.chip.scroll_cue": "Full analysis below ↓",

    # ---------------------------------------------------------------
    # Deep Dive FIRST SCREEN (pre-search). The empty state used to be
    # three instructions stacked on top of each other - a grey caption,
    # an st.info telling you to search, then a "Try one:" pill label -
    # and nothing at all showing what a Deep Dive actually produces.
    # It now leads with the question the page answers, then renders a
    # real, cached Deep Dive for a rotating ticker underneath the search
    # box. See _render_dd_empty_state() in app.py.
    # ---------------------------------------------------------------
    "dd.empty.headline": (
        "What is this company worth, and is now a sane time to buy it?"
    ),
    "dd.empty.sub": (
        "A live DCF built from the company's own cash flows, a quality "
        "score from reported fundamentals, and a read on whether the "
        "crowd is fearful or greedy - every input stated, every estimate "
        "flagged."
    ),
    "dd.empty.example": "Today's example",
    "dd.empty.open_full": "Open the full Deep Dive →",
    "dd.empty.drivers": "What drives it",
    "dd.empty.price_word": "Price",
    "dd.empty.iv_word": "vs intrinsic",
    "dd.empty.mos_word": "margin of safety",
    "dd.empty.spark_cap": "6-month close",
    "dd.empty.f_quality": "Quality",
    "dd.empty.f_moat": "Moat",
    "dd.empty.f_mood": "Crowd mood",
    "dd.empty.f_attention": "Attention",

    "dd.kpi.price": "Price",
    "dd.kpi.intrinsic_value": "Intrinsic Value",
    "dd.kpi.mos_label": "Margin of safety (discount to estimated worth)",
    "dd.kpi.value_score": "Value Score",
    "dd.kpi.long_score": "Long Score",
    "dd.kpi.signal": "Signal",

    # Deep Dive/Scanner Value Score line (1 Oct 2026, owner-directed): the
    # headline tile's "?" tooltip, explaining both the headline (live-
    # attention) number and the Scanner/Top 100 sub-line beneath it in
    # one sentence each - replaces METRIC_HELP["Value Score"]/["Long
    # Score"] for this one tile only (that dict stays English-only
    # everywhere else). Same text serves both the factual "Value Score"
    # tile and the admin "Long Score" tile, since the sentence itself
    # never names either label.
    "dd.kpi.value_score_help": (
        "A 0-100 score blending business quality, valuation against "
        "intrinsic value, market psychology and live news/social/search "
        "attention, weighted so no single factor can dominate. The figure "
        "below it (when shown) is the same formula used across the "
        "Scanner and Top 200, without today's live attention, so this "
        "company can be compared row-for-row with those pages - see "
        "Methodology."
    ),
    "dd.kpi.value_score_help_moat": (
        "A 0-100 score blending business quality, valuation against "
        "intrinsic value, market psychology, moat durability and live "
        "news/social/search attention, weighted so no single factor can "
        "dominate. The figure below it (when shown) is the same formula "
        "used across the Scanner and Top 200, without today's live "
        "attention, so this company can be compared row-for-row with "
        "those pages - see Methodology."
    ),
    # Sub-line beneath the headline tile when the headline (live
    # attention) and the Scanner/Top 100 figure (lite, no live
    # Discovery) differ by >= 0.1 - see app.py's _dd_headline_and_score.
    # Carries a literal "{score}" placeholder: called WITHOUT a `score=`
    # kwarg so i18n.t() returns it unformatted, and app.py's own
    # _dd_value_score_lite_subline_html() substitutes the bold blue
    # number span itself (see that function's docstring for why).
    "dd.kpi.value_score_subline": (
        "Scanner & Top 200 score: {score} (without today's live attention)"
    ),
    # TASK 35 item A2 (6 Nov 2026, Director-directed): shown as a SECOND
    # subline, only while TOP200_MOAT_BLEND_LIVE is off - same literal
    # "{score}" placeholder convention as dd.kpi.value_score_subline
    # above (app.py's _dd_value_score_lite_subline_html() substitutes
    # the bold number span itself).
    "dd.kpi.value_score_subline_moat_pending": (
        "with moat (pending Top 200 switch): {score}"
    ),

    "dd.gauge.quality": "Quality - {label}",
    "dd.gauge.psychology": "Psychology - {label}",
    "dd.gauge.discovery": "Discovery - {label}",
    "dd.gauge.moat": "Moat - {label}",
    # Commit 3 (2 Oct 2026, owner-directed): shown next to the Moat
    # gauge - how many of the 4 possible pillars (Excess-return spread,
    # Persistence, Pricing power, Reinvestment) actually got computed
    # for this ticker, derived from the existing components list (a
    # dropped pillar is simply absent from it) - no scoring change,
    # display only. {mode} is dd.moat_pillars_mode_financials below when
    # moat_mode=="financials", else "".
    "dd.moat_pillars_measured": "{measured} of 4 pillars measured{mode}",
    "dd.moat_pillars_mode_financials": " (financials mode)",
    # Moat/MOS follow-up (13 Sep 2026): no {label} suffix here (unlike
    # Quality/Psychology/Discovery/Moat) - "Margin of Safety - UNDERVALUED"
    # overflowed the gauge's own 220-unit-wide SVG viewBox and got clipped
    # (caught via a visual preview, not by any of these unit checks -
    # nothing checks rendered TEXT WIDTH). Same fix already used by
    # dd.gauge.value_score above: drop the verdict from the sublabel since
    # it's already shown in the chip right below the gauge.
    "dd.gauge.mos": "Margin of Safety",
    "dd.gauge.value_score": "Value Score",
    "dd.gauge.long_score": "Long Score - {label}",
    # "Trade Setup" is kept as-is in both languages - the already-shipped
    # ES methodology page (site_content.py) keeps this exact English term
    # inside its own Spanish paragraphs ("El **Trade Setup** responde..."),
    # so inventing a translated name here would contradict a term the
    # owner has already published.
    "dd.gauge.trade_setup": "Trade Setup - {label}",

    # Cleanup round, Part 3: the signed-out email-capture box directly
    # under the verdict line (_render_conversion_email_hook).
    "hook.next_report": (
        "**{ticker} reports on {date}.** Get the before/after analysis "
        "by email when it does:"
    ),
    "hook.generic": "Get notified when {ticker}'s numbers change:",
    "hook.email_label": "Email address",
    "hook.email_placeholder": "you@example.com",
    "hook.notify_me": "Notify me",
    "hook.invalid_email": "That doesn't look like a valid email address.",
    "hook.enter_code": "Enter the 6-digit code sent to {email}.",
    "hook.code_label": "6-digit code",
    "hook.verify": "Verify",
    "hook.resend": "Resend code",
    "hook.done": (
        "Done — you'll get {ticker}'s report analysis. You're signed in."
    ),

    # Cleanup round, Part 3: Ask-AI quota/sign-in messages
    # (ai_gate.check()'s lang-aware messages - see that module's own
    # docstring for which call sites pass lang through).
    "aigate.sign_in": "Sign in to ask a question.",
    "aigate.temp_unavailable": (
        "AI features are temporarily unavailable - please try again shortly."
    ),
    "aigate.monthly_cap": (
        "AI features have reached this month's usage cap - back next month."
    ),
    "aigate.plus_monthly_limit": (
        "You've used all {limit} questions included this month - resets "
        "on the 1st."
    ),
    "aigate.plus_daily_limit": (
        "You've reached today's limit of {limit} questions - back tomorrow."
    ),
    "aigate.free_daily_limit": (
        "You've used your {limit} free questions today - come back "
        "tomorrow, or subscribe for 300/month."
    ),

    # Cleanup round, Part 3/Español Part 4: the "new research is up"
    # broadcast email (announce_engine.py) - one representative
    # conversion-pass email flow given an ES variant, selected per
    # recipient via email_auth.get_signup_lang(). The date stamp's month
    # abbreviation was left un-localized here (a documented, accepted
    # gap) - closed in Español completion, Part 2 via format_date_dmy()
    # below, a small manual month-abbreviation map rather than a Spanish
    # server locale dependency.
    "email.announce.subject": "New research on StocksDeepDive: {tickers}",
    "email.announce.heading": "New research is up",
    "email.announce.intro": (
        "The Rational Compounder research workbook was rebuilt on "
        "{date}. Click any ticker below for its live research page."
    ),
    "email.announce.th_ticker": "Ticker",
    "email.announce.th_change": "What changed",
    "email.announce.tag_added": "Added",
    "email.announce.tag_updated": "Updated",
    "email.announce.footer": (
        "Factual information only - this email links to data and "
        "calculator outputs computed from stated inputs; it contains no "
        "recommendations to buy, hold or sell any security. You're "
        "receiving this because you asked to be emailed when this "
        "research updates. To stop, reply STOP, or open any research "
        "page above and click \"Following - click to stop\" (or unfollow "
        "while signed in) on the site."
    ),

    # ---------------------------------------------------------------
    # Español completion instruction, Part 1: remaining on-page Deep
    # Dive coverage flagged by the cleanup round's own Part 3 report.
    # Deliberately still NOT covered (documented, same convention as
    # every prior gap list): the reverse-DCF/Compounder-View methodology
    # popover bodies (multi-paragraph, a separate large translation body
    # of their own), data-table column headers (peer table, insider
    # filings table, results-day before/after table - risk of breaking
    # column_config references for low visible payoff), the alert
    # control's threshold-setting widgets, the checklist's tickbox list
    # items, and engine-computed status words (unchanged rule).
    # ---------------------------------------------------------------
    "dd.plain.value_score": (
        "In plain English: one number blending business quality, price "
        "versus estimated value, crowd psychology, and market attention."
    ),
    "dd.plain.quality": (
        "In plain English: how strong the underlying business is - "
        "profitability, balance sheet strength, and growth - judged "
        "from its own financial statements."
    ),
    "dd.plain.psychology": (
        "In plain English: whether the crowd trading this stock right "
        "now looks fearful, calm, or greedy, read from recent price "
        "behaviour."
    ),
    "dd.plain.discovery": (
        "In plain English: how much attention this stock is getting "
        "right now, from search interest, news, and trading volume."
    ),
    "dd.plain.moat": (
        "In plain English: how well this business's profits are "
        "protected from competitors, based on returns on capital and "
        "margin durability."
    ),
    "dd.plain.mos": (
        "In plain English: how much cheaper today's price is than what "
        "the model estimates the business is worth."
    ),

    # SECTION B, COMMIT B2 of instruction_top200_amendments_and_
    # currency_view.md (5 Oct 2026): the currency-risk note directly
    # under the margin of safety. Currency codes only, no dollar sign
    # (the task's own rule) - note "about {avg}%"/"between {low}% and
    # {high}%" are already-formatted one-decimal strings supplied by
    # app.py's _render_currency_note(), not raw floats.
    "dd.currency_note.signed_out": (
        "Investing from another currency? Sign in to see what currency "
        "movement does to this margin of safety."
    ),
    "dd.currency_note.no_home_set": "Set your home currency to see the currency view.",
    "dd.currency_note.set_home_button": "Set home currency",
    "dd.currency_note.not_available": (
        "The currency view is not available for {stock}/{home} "
        "(not enough exchange-rate history for this pair)."
    ),
    "dd.currency_note.full": (
        "Home currency {home}. This stock is priced in {stock}. If the "
        "exchange rate returns to its 10-year average, the margin of "
        "safety reads about {avg}% (currency-adjusted value: {stock} "
        "{adj_avg}). Within the usual range of the rate it reads between "
        "{low}% (currency-adjusted value: {stock} {adj_low}) and {high}% "
        "(currency-adjusted value: {stock} {adj_high}). A described "
        "calculation, not a forecast."
    ),
    "dd.currency_note.change_button": "change",
    "dd.currency_note.see_tool_button": "See the currency view",
    # Director, 8 Oct 2026 (delivered with the PUSH 1 go-ahead message):
    # one short explanatory line for the "currency-adjusted value" label
    # above - what it means, once, rather than repeated per figure.
    "dd.currency_note.adjusted_value_explainer": (
        "What the estimate is worth to a {home} investor at that "
        "exchange rate, in today's {stock}."
    ),

    # Part 43 (12 Sep 2026): these four headers used to say "(points
    # contributed by each factor)"/"(weighted terms)" - itself a hint at
    # the recipe - now "relative influence", matching the Option 2
    # restyle's own header exactly (quality_gauge_refine_mock.html).
    # dd.chart.points_* below are now unused by these four (Option 2 has
    # no points/x-axis at all) but left defined/untranslated-unused
    # rather than deleted, same low-risk convention as _dd_contrib_chart
    # itself being left in place unused - see that function's own Part
    # 43 comment.
    # Part 44.1 (13 Sep 2026): the "· relative influence" suffix dated
    # from the Part 43 Option 2 (no-numbers) chart; the Part 43 amendment
    # brought the numeric labels back, so the suffix no longer describes
    # what's shown. Dropped here to the plain form; keys unchanged.
    "dd.chart.driving_score": "What's driving the {score_word}",
    "dd.chart.points_score": "Points toward {score_word}",
    "dd.chart.driving_quality": "What's driving Quality",
    "dd.chart.points_quality": "Points toward Quality",
    "dd.chart.driving_psychology": "What's driving Psychology",
    "dd.chart.points_psychology": "Points toward Psychology",
    "dd.chart.driving_discovery": "What's driving Discovery",
    "dd.chart.points_discovery": "Points toward Discovery",
    "dd.chart.driving_moat": "What's driving Moat",
    "dd.chart.points_moat": "Points toward Moat",
    "dd.chart.driving_trade_setup": "What's driving the Trade Setup Score",
    "dd.chart.points_trade_setup": "Points toward Setup Score",

    # Part 43: the Option 2 drivers chart's own caption (43.2), the 5-step
    # verbal scale used for its hover text/text-description AND for the
    # "Explain this" AI popover's own qualitative context (43.3.1's
    # _dd_driver_tier_key), and the pass/fail words for Trade Setup's
    # gate chart's own text-description override (43.3.4).
    "dd.driver.caption": (
        "Bars show each factor's relative influence on this company's "
        "score - the ingredients are public, the recipe is ours."
    ),
    "dd.driver.text_none": "No drivers to show for this score yet.",
    "dd.driver.strong_positive": "strong positive contributor",
    "dd.driver.solid_positive": "positive contributor",
    "dd.driver.moderate_positive": "moderate contributor",
    "dd.driver.minor_positive": "minor contributor",
    "dd.driver.negligible_positive": "negligible contributor",
    "dd.driver.strong_drag": "significant drag",
    "dd.driver.notable_drag": "notable drag",
    "dd.driver.moderate_drag": "moderate drag",
    "dd.driver.slight_drag": "slight drag",
    "dd.driver.negligible_drag": "negligible drag",
    "dd.driver.gate_pass": "pass",
    "dd.driver.gate_fail": "fail",

    "dd.history.title": "{score_word} over time",
    "dd.history.show_quality": "Show Quality",
    "dd.history.show_moat": "Show Moat",
    "dd.history.mos_title": "MOS over time",
    "dd.history.caption": "Computed nightly; gaps = days the stock wasn't scanned.",

    "dd.price.title": "Last 6 months",
    "dd.price.legend_price": "Price",
    "dd.price.entry_zone": "Entry zone {value}",

    "dd.rdcf.heading": "What the price implies",
    "dd.rdcf.forecast_caption": "A described calculation from stated inputs, not a forecast.",
    "dd.rdcf.implied_growth": "Implied growth",
    "dd.rdcf.model_growth": "Model growth",
    "dd.rdcf.marker_capped": "Marker capped at -10%/30% for readability.",
    "dd.rdcf.default_note": (
        "Rests on a default/estimated free cash flow input - see the "
        "note under Intrinsic Value above."
    ),

    "dd.peer.heading": "Peer context",
    "dd.peer.no_data": "No peer data yet for {ticker} - not in a scanned overnight universe yet.",
    "dd.peer.not_available_market": "Peer comparison not available for this market yet.",
    "dd.peer.provenance": "vs last night's overnight scan (attention-lite).",
    "dd.peer.no_rankable": "No rankable scores for this ticker yet.",
    "dd.peer.closest_peers": "Closest peers - {source}",
    "dd.peer.compare_button": "Compare these →",
    "dd.peer.no_peers": "No peers found in {universe} to compare against.",
    "dd.peer.pct_top": "top {pct}%",
    "dd.peer.pct_bottom": "bottom {pct}%",
    "dd.peer.of": "of",

    "dd.heading.dividends": "Dividends",
    "dd.heading.insider": "Insider & capital",
    "dd.insider.not_available_market": "Insider filings not available for this market yet.",
    "dd.heading.growth_economics": "Growth economics",
    "dd.growth_economics.not_available": "Card extras not available yet.",

    # Deep Dive first-screen instruction, Part 3: the compact popover
    # triggers in the new Watchlist/Alerts/Checklist action row under the
    # header - fixed, ticker-free labels (the ticker context that used to
    # live in the old expander/button labels now sits as the first line
    # inside each popover instead - see dd.alert.expander/dd.checklist.
    # expander just below, both still used, just no longer as the outer
    # trigger text).
    "dd.actions.watchlist_button": "☆ Watchlist",
    "dd.actions.alerts_button": "\U0001F514 Alerts",
    "dd.actions.checklist_button": "\U0001F4CB Checklist",
    # Fix round 11 #1: the old full-width "Email me when research
    # updates / Also notify on this device" card is now this compact
    # popover pill, shared by Deep Dive's action row (_render_dd_
    # action_row) and Research's own header row (_render_research_
    # detail) - same trigger label/key on both pages.
    "dd.actions.follow_button": "\U0001F514 Follow research",

    "dd.alert.expander": "\U0001F514 Alert me when {ticker}...",
    "dd.alert.signin_prompt": (
        "Sign in (top left) to get an email or push notification when "
        "{ticker}'s own computed numbers cross a line you choose."
    ),

    "dd.checklist.expander": "\U0001F4CB My checklist for {ticker}",
    "dd.checklist.signin_prompt": (
        "Sign in (top left) to keep a private pre-purchase checklist and "
        "thesis note for {ticker}."
    ),

    "dd.download.popover": "\U0001F4E5 Download data",
    "dd.download.caption": "Everything on this page for {ticker}, as a spreadsheet.",
    "dd.download.xlsx_button": "Compounder View workbook (.xlsx)",
    "dd.download.csv_button": "Valuation + Scores (.csv)",
    "dd.download.xlsx_failed": "Workbook couldn't be built right now.",
    "dd.download.csv_failed": "CSV couldn't be built right now.",
    "dd.download.fair_value_omitted": (
        "Fair Value sheet omitted from the workbook - subscribe to "
        "include it."
    ),

    "dd.copytext.button_label": "Copy as text",

    "gate.results_full_label": "the full {page_label} results",
    "gate.results_teaser": (
        "Valuation (Intrinsic Value, MOS), Quality, Psychology, "
        "Discovery, and Trade Setup detail for every stock above."
    ),

    "dd.legend.quality": "Quality",
    "dd.legend.moat": "Moat",
    "dd.legend.mos": "MOS",

    "dd.results.heading": "Reported on {date} - before/after",
    "dd.results.stale_warning": (
        "The \"after\" figures below may still rest on a statement Yahoo "
        "hasn't fully ingested yet - re-checked automatically a few days "
        "after the report; if these look unchanged from \"before\", check "
        "back in a few days."
    ),
    "dd.results.what_moved": "What moved:",
    "dd.results.footer_caption": (
        "A computed before/after comparison from this site's own scoring - "
        "described calculation, not a recommendation."
    ),

    # Español completion, Part 1b: the email sign-in popover's own internal
    # copy (paywall_engine._render_signin_control - previously a documented
    # gap) and the plain-string messages email_auth.send_code()/
    # verify_code() return (also previously a documented gap). Placeholders
    # ({email}) are pre-formatted values passed through **fmt, same
    # discipline as the rest of this file.
    "signin.google_button": "Continue with Google",
    "signin.or_divider": "or",
    "signin.email_label": "Email address",
    "signin.email_placeholder": "you@example.com",
    "signin.website_honeypot_label": "Website",
    "signin.send_code_button": "Email me a sign-in code",
    "signin.code_label": "6-digit code",
    "signin.code_placeholder": "123456",
    "signin.verify_button": "Verify",
    "signin.resend_button": "Resend code",

    "email_auth.invalid_email": "That doesn't look like a valid email address.",
    "email_auth.not_configured": "Email sign-in isn't available right now - try Google.",
    "email_auth.too_many_ip": (
        "Too many codes requested from this connection today - please try "
        "again tomorrow."
    ),
    "email_auth.too_many_today": (
        "Too many codes requested today - please try again tomorrow."
    ),
    "email_auth.send_failed": "Couldn't send the email right now - please try again.",
    "email_auth.code_sent": "Code sent to {email} - check your inbox (and spam folder).",
    "email_auth.enter_code": "Enter the 6-digit code from the email.",
    "email_auth.no_code": "No code on record - request a new one.",
    "email_auth.too_many_attempts": "Too many wrong attempts - request a new code.",
    "email_auth.code_expired": "That code has expired - request a new one.",
    "email_auth.wrong_code": "Wrong code - check the email and try again.",
    "email_auth.signed_in": "Signed in.",

    # Español completion, Part 1b (found while wiring the sign-in popover):
    # _render_follow_control's own inline email/code flow duplicates that
    # same flow's strings verbatim (shared by page_research and
    # page_deep_dive) - translated here for consistency rather than left
    # as a second, English-only copy sitting right next to the now-
    # translated one. Reuses signin.*/email_auth.invalid_email for the
    # strings that are identical; these are just the ones unique to it.
    "follow.notify_button": "Notify me",
    "follow.caption": "Get an email when {ticker}'s research updates.",
    "follow.enter_code_prompt": "Enter the 6-digit code sent to {email} for {ticker}.",
    "follow.following_label": "🔔 Following — click to stop",
    "follow.notify_label": "🔔 Email me when research updates",
    "follow.save_failed": "Couldn't save right now - please try again.",

    # Español completion, Part 1b (found while covering blog): the blog
    # post's end-of-article subscribe box (blog_render._blog_subscribe_
    # html) had no lang parameter at all - a Spanish blog post showed an
    # English subscribe box. Now driven by the POST's own lang (post_lang
    # in render_post()), a separate concept from the rest of the site's
    # ?lang=es query-param toggle - see blog_render.py's own "Español
    # instruction, Part 3" comment on post_lang.
    "blog.subscribe.already_heading": "You're on the list.",
    "blog.subscribe.already_body": "You'll get the next research note by email.",
    "blog.subscribe.heading": "Get the next research note by email &mdash; free.",
    "blog.subscribe.email_placeholder": "you@example.com",
    "blog.subscribe.subscribe_button": "Subscribe",
    "blog.subscribe.code_placeholder": "123456",
    "blog.subscribe.verify_button": "Verify",
    "blog.subscribe.done": "Done &mdash; you're on the list.",
    "blog.subscribe.js_invalid_email": "That doesn't look like a valid email address.",
    "blog.subscribe.js_sending": "Sending...",
    "blog.subscribe.js_checking": "Checking...",
    "blog.subscribe.js_network_error": "Couldn't reach the server - please try again.",
    "blog.subscribe.js_wrong_code_fallback": "Wrong code - try again.",

    # Español completion, Part 2: the weekly watchlist digest email
    # (digest_engine.py) - subject + body chrome only. The data table
    # itself (ticker/price/IV/MOS/score rows, and its column headers) stays
    # untranslated, same deferred-table-header policy as the in-app peer/
    # insider/results-day tables in Part 1 - it's numbers plus a "Ticker"/
    # "Price"/etc. header row, not prose. Selected per-recipient via
    # email_auth.get_signup_lang(email), never the sender/admin's own
    # session - same pattern announce_engine.py already uses.
    "email.digest.subject_factual": "Your StocksDeepDive watchlist - weekly update",
    "email.digest.subject_signal": "Your StocksDeepDive watchlist - weekly signals",
    "email.digest.heading": "Your watchlist this week",
    "email.digest.intro": (
        "Weekly re-score of the stocks you saved, as of {date}. Click any "
        "ticker for its full live Deep Dive."
    ),
    "email.digest.disclaimer_factual": (
        "Factual information and calculator outputs only - this email "
        "describes data and model outputs computed from stated inputs; it "
        "contains no recommendations to buy, hold or sell any security."
    ),
    "email.digest.disclaimer_general": (
        "General information only - not financial advice; scores and "
        "signals are model outputs and do not consider your personal "
        "circumstances."
    ),
    "email.digest.footer_note": (
        "Scored without news/social attention inputs (the weekly digest "
        "uses the attention-lite model). You're receiving this because "
        "{email} saved a watchlist on StocksDeepDive while signed in. To "
        "stop these, remove all stocks from your watchlist on the site."
    ),

    # Mega-batch Part 36: the "get the next deep dive by email" capture
    # box (research page bottom / blog post bottom / once on the home
    # page - newsletter_store.py) plus its confirm/notify/unsubscribe
    # emails and landing pages. Deliberately separate key family from
    # "blog.subscribe.*" above (the older, still-live follow_store.
    # ALL_TICKERS box) - see newsletter_store.py's own module docstring
    # for why these are two distinct mechanisms today.
    "email_signup.heading": "\U0001F4EC Get the next deep dive by email",
    "email_signup.sub": (
        "One email when new research or a new post goes live. No spam, "
        "unsubscribe anytime."
    ),
    "email_signup.email_placeholder": "you@example.com",
    "email_signup.submit_button": "Notify me",
    "email_signup.subscribe_button": "Subscribe",
    "email_signup.signed_in_confirmed": "You're subscribed with {email}.",
    "email_signup.signed_in_pending": (
        "Check your inbox to confirm {email} - we've sent a confirmation "
        "link."
    ),
    "email_signup.invalid_email": "Enter a valid email address.",
    "email_signup.not_configured": "Email signup isn't available right now.",
    "email_signup.too_many": "Too many attempts today - please try again tomorrow.",
    "email_signup.send_failed": "Couldn't send the confirmation email - please try again.",
    "email_signup.already_confirmed": "You're already on the list.",
    "email_signup.pending_resent": (
        "You're already on the list - check your inbox to confirm."
    ),
    "email_signup.sent": "Check your inbox and click the link to confirm.",

    "email.newsletter_confirm.subject": "Confirm your StocksDeepDive email updates",
    "email.newsletter_confirm.heading": "Confirm your email",
    "email.newsletter_confirm.body": (
        "Click below to start getting an email when new research or a "
        "new post goes live."
    ),
    "email.newsletter_confirm.button": "Confirm subscription",
    "email.newsletter_confirm.ignore": (
        "If you didn't request this, just ignore this email - you won't "
        "be subscribed unless you click the link."
    ),

    "email.newsletter_notify.subject": "New on StocksDeepDive: {title}",
    "email.newsletter_notify.heading": "New post",
    "email.newsletter_notify.cta": "Read it →",
    "email.newsletter_notify.footer": (
        "You're receiving this because {email} subscribed to StocksDeepDive "
        "email updates."
    ),
    "email.newsletter_notify.unsubscribe": "Unsubscribe",

    "newsletter_confirm_page.body": (
        "You're on the list - we'll email you when new research or a new "
        "post goes live."
    ),
    "newsletter_confirm_page.expired": (
        "This confirmation link has expired. Please sign up again."
    ),
    "newsletter_confirm_page.invalid": "This confirmation link isn't valid.",
    "newsletter_confirm_page.back": "Back to StocksDeepDive",

    "newsletter_unsub_page.body": "You won't receive any more StocksDeepDive emails.",
    "newsletter_unsub_page.invalid": (
        "This unsubscribe link isn't valid (it may already have been used)."
    ),
    "newsletter_unsub_page.back": "Back to StocksDeepDive",

    # Español completion, Part 2: metric alerts ("condition met" email +
    # push template, alert_engine.py). These are a NEW, email-only label
    # lookup ("alert.metric.*") - deliberately separate from alert_engine.
    # METRIC_LABELS (which app.py's Deep Dive "Your alerts for {ticker}:"
    # list also reads directly and which Part 1 explicitly left as a
    # deferred widget-internals gap) so that decision isn't silently
    # reopened here; this dict only feeds the email/push text.
    "alert.metric.mos_pct": "MOS",
    "alert.metric.value_score": "Value Score",
    "alert.metric.quality": "Quality",
    "alert.metric.moat": "Moat",
    "alert.metric.price": "Price",
    "alert.metric.intrinsic_value": "Intrinsic value",
    "alert.metric.moat_state": "Moat state",
    "alert.metric.valuation_label": "Valuation",
    "alert.op.crossed_above": "crossed above",
    "alert.op.crossed_below": "crossed below",
    "alert.condition_numeric": "{label} {op} {threshold} (now {current})",
    "alert.condition_categorical": "{label} became {value}",
    "alert.hit_message": (
        "{ticker} — condition met: {condition}. Described calculation, "
        "not a recommendation. Open the Deep Dive →"
    ),
    "email.alert.subject_one": "{n} alert condition met tonight",
    "email.alert.subject_many": "{n} alert conditions met tonight",
    "email.alert.heading_one": "{n} alert condition met tonight",
    "email.alert.heading_many": "{n} alert conditions met tonight",
    "email.alert.footer": (
        "Each line above describes a calculation you asked StocksDeepDive "
        "to watch, computed from this site's own data - not a "
        "recommendation to buy, hold or sell any security. Manage or "
        "delete your alerts any time from a stock's Deep Dive page or My "
        "Portfolio &rarr; My alerts."
    ),
    "push.alert.body": "Tap to see what triggered on StocksDeepDive.",

    # Español completion, Part 2: results-day notification email/push
    # (results_engine.py). `moved` items are engine-generated text
    # (results_engine's own "what moved" sentences), stay untranslated -
    # same as app.py's before/after card in Part 1.
    "email.results.subject": "{ticker} reported on {date} - before/after",
    "email.results.reported_on": "reported on {date}",
    "email.results.no_moves": "No material change computed.",
    "email.results.vs_line": "Value Score now {vs}.",
    "email.results.footer": (
        "A computed before/after comparison from this site's own scoring "
        "- not a recommendation to buy, hold or sell any security. Full "
        "before/after on the Deep Dive page above."
    ),
    "email.results.push_fallback": "{ticker} reported on {date}.",

    # Español completion, Part 2: portfolio AI watchdog email/push
    # (portfolio_watchdog_engine.py). The AI-written brief text itself
    # (result["text"]) is asked to be written in Spanish directly by the
    # model (see that module's own _SYSTEM_PROMPT addition) rather than
    # translated after the fact - same one AI call, same ai_gate cost, per
    # the instruction's "instruct the model to write ... in Spanish" note
    # for the weekly brief, applied here too for the same reason (an
    # English AI paragraph next to a translated label/heading would be a
    # visible, jarring gap). "email.ai_label" is IDENTICAL EN text to
    # ai_client.ANSWER_LABEL (kept as a separate i18n key rather than
    # changing that shared constant, since ANSWER_LABEL is also used by
    # several admin-only English tools in app.py that are out of scope).
    "email.watchdog.subject": "StocksDeepDive portfolio watchdog: {tickers}",
    "email.watchdog.heading_one": "Portfolio watchdog - {n} holding changed",
    "email.watchdog.heading_many": "Portfolio watchdog - {n} holdings changed",
    "email.watchdog.intro": (
        "Something material moved since your last brief, as of {date}. "
        "Click any ticker for its full live Deep Dive."
    ),
    "email.watchdog.footer": (
        "Factual information only - each summary above describes data and "
        "model outputs computed from stated inputs; it contains no "
        "recommendations to buy, hold or sell any security, and is "
        "written by an AI model from your saved thesis and this site's "
        "own numbers, not by a person. You're receiving this because you "
        "turned on the AI watchdog for a portfolio on StocksDeepDive - "
        "turn it off any time in that portfolio's Portfolio settings."
    ),
    "email.ai_label": "AI-written summary of the site's data - not advice",
    "push.watchdog.title": "Portfolio watchdog: {tickers}",
    "push.watchdog.body": "Tap to see what changed on StocksDeepDive.",
    "push.watchdog_thesis.title": "{ticker}: results may challenge your thesis",
    "push.watchdog_thesis.body": "Tap to see which thesis point the latest results affect.",

    # Español completion, Part 2: the personalised weekly brief
    # (weekly_brief_engine.py) - subject/heading/intro/section headings/
    # footer chrome. The AI-written intro paragraph(s) are requested
    # directly in Spanish from the model (see _BRIEF_SYSTEM_PROMPT_ES_
    # SUFFIX in that module) rather than translated after the fact - same
    # approach as the watchdog brief above, and the one this instruction
    # explicitly asks for on this email. The watchlist/health data tables
    # (rows AND column headers) stay untranslated, same deferred policy
    # as digest_engine.py's identical table just above.
    "email.brief.subject_ai": "Your StocksDeepDive weekly brief",
    "email.brief.heading": "Your weekly brief",
    "email.brief.intro": "As of {date}. Click any ticker for its full live Deep Dive.",
    "email.brief.reporting_this_week": "Reporting this week:",
    "email.brief.full_calendar_link": "Full results calendar →",
    "email.brief.health_heading": "Portfolio health",
    "email.brief.posts_heading": "New research this week",
    "email.brief.footer_note": (
        "Scored without news/social attention inputs (this brief uses "
        "the attention-lite model). You're receiving this because "
        "{email} saved a watchlist on StocksDeepDive while signed in. To "
        "stop these, remove all stocks from your watchlist on the site."
    ),

    # top5_au_us instruction: the home page "Tonight's top 5" strip,
    # replacing the old single ASX-200-only table with one per country,
    # each drawn from every universe of that country (snapshot_store,
    # deduped by ticker - see snapshot_store.all_public_rows()'s own
    # docstring for why that dedup is free with this table's schema).
    # {country} is itself localized via home.top5.country_au/country_us
    # below, not hardcoded into this template.
    "home.top5.kicker": "TONIGHT'S TOP 5",
    "home.top5.heading": "Tonight's top 5 — {country}",
    "home.top5.country_au": "Australia",
    "home.top5.country_us": "USA",
    # Stage 1b (3 Oct 2026, Director-directed): FTSE/TSX universes are
    # PRIVATE by default (see scan_store.is_private_universe()) and so
    # never reach this homepage teaser while private - added here
    # anyway, same place/style as every other country label, so nothing
    # is missing the day Andrew removes them from PRIVATE_UNIVERSES.
    "home.top5.country_uk": "United Kingdom",
    "home.top5.country_ca": "Canada",
    # Stage 1 Japan, Commit B (3 Oct 2026, Director-directed) - same
    # future-proofing status as the UK/CA labels just above.
    "home.top5.country_jp": "Japan",
    "home.top5.col_ticker": "Ticker",
    "home.top5.col_price": "Price",
    "home.top5.col_value_score": "Value Score",
    "home.top5.col_valuation": "Valuation",
    "home.top5.col_universe": "Universe",
    "home.top5.caption": (
        "From the latest overnight scans across all covered universes "
        "(nightly + weekly) — a sort result from described calculations, "
        "not a recommendation. Full tables in the {link}"
    ),
    "home.top5.no_scan": "No overnight scan yet for {country}.",
    "home.top5.as_of": "as of {day}",

    # Top 100 Commit 4 (25 Sep 2026, owner-reported): homepage teaser
    # for the now-public Top 100 page - same key-naming/structure as
    # home.top5.* right above, just a different section.
    "home.top100_teaser.kicker": "AI-SCORED QUALITY SHORTLIST",
    "home.top100_teaser.heading": "Top 200 — today's top 5 by Research Score",
    "home.top100_teaser.col_rank": "#",
    "home.top100_teaser.col_ticker": "Ticker",
    "home.top100_teaser.col_company": "Company",
    "home.top100_teaser.col_score": "Research Score",
    "home.top100_teaser.col_sentiment": "Sentiment",
    "home.top100_teaser.caption": (
        "AI-assisted qualitative scoring across ten quality dimensions, "
        "combined with valuation — a sort result from described "
        "calculations, not a recommendation. {link}"
    ),
    "home.top100_teaser.cta": "See the full Top 200",

    # Next-batch instruction, Part 1: full home-page ES coverage - the
    # hero, toolkit cards, "how it works" steps, results-day/calendar
    # strips, compounder-coverage section, blog section, CTA band, and the
    # natural-language screening teaser (shared with Scanner). Every EN
    # value below is the exact string that rendered before this pass, so
    # lang=="en" stays byte-identical; only the ES dict adds a translation.
    "home.hero.title_factual": "The <em>data and models</em> behind a valuation judgment.",
    "home.hero.sub_factual": (
        "Live intrinsic values, quality calculations, psychology and discovery "
        "readings &mdash; computed for any ASX or US stock, with <b>every input "
        "stated and every estimate flagged</b>. The judgment stays yours."
    ),
    "home.hero.title_signal": "Know what a stock is <em>worth</em> &mdash; and whether now is a sane entry.",
    "home.hero.sub_signal": (
        "One score that combines <b>value, quality, crowd psychology and market "
        "attention</b> &mdash; computed live for any ASX or US stock. No noise, "
        "no hidden assumptions: every estimated number is flagged."
    ),
    "home.hero.search_aria": "Ticker search",
    "home.hero.search_placeholder": "CSL.AX or AAPL  ·  or two tickers to compare: CSL.AX BHP.AX",
    "home.hero.analyze_button": "Analyze",
    "home.hero.search_hint": (
        "One ticker = full Deep Dive &middot; Two or more = side-by-side "
        "Comparison &middot; ASX + US mixed freely"
    ),

    "home.toolkit.kicker": "THE TOOLKIT",
    # Part 18 (6 Sep): Tools joins the toolkit row as a sixth tile, so
    # "Five ways in" (Second amendment to Part 5) became six.
    "home.toolkit.h2": "Six ways in. One consistent model.",
    "home.toolkit.secsub_factual": (
        "Every tool runs the same engine &mdash; the same DCF model, the same "
        "quality calculation, the same psychology read &mdash; so the numbers "
        "always agree with each other."
    ),
    "home.toolkit.secsub_signal": (
        "Every tool runs the same engine &mdash; the same DCF, the same quality "
        "tests, the same psychology read &mdash; so the numbers always agree "
        "with each other."
    ),
    "home.toolkit.card1_title": "Stock Deep Dive",
    "home.toolkit.card1_desc_factual": (
        "The full picture for one ticker: intrinsic value vs today's price, "
        "what drives the Value Score, and psychology and discovery readings "
        "&mdash; every input stated."
    ),
    "home.toolkit.card1_desc_signal": (
        "The full picture for one ticker: intrinsic value vs price, what "
        "drives the Long Score, crowd psychology, and a technical entry zone "
        "with stop &amp; targets."
    ),
    "home.toolkit.card2_title": "Side-by-side Comparison",
    "home.toolkit.card2_desc_factual": (
        "Two or more tickers lined up on identical calculations &mdash; "
        "intrinsic value, quality calculation, psychology &mdash; as "
        "colour-coded data bars."
    ),
    "home.toolkit.card2_desc_signal": (
        "Two or more tickers lined up on identical criteria &mdash; "
        "valuation, quality, sentiment, trend, trade setup &mdash; as "
        "colour-coded bars and verdict pills."
    ),
    "home.toolkit.card3_title": "Stock Scanner",
    "home.toolkit.card3_desc_factual": (
        "A whole index &mdash; ASX 200, S&amp;P 500 and more &mdash; as one "
        "sortable data table, computed nightly, with an optional sector "
        "filter. Sorting is arithmetic."
    ),
    "home.toolkit.card3_desc_signal": (
        "Rank a whole index &mdash; ASX 200, S&amp;P 500 and more &mdash; by "
        "Long Score, with an optional sector filter. Find what to look at, "
        "not just check what you already own."
    ),
    "home.toolkit.card4_title": "Rational Compounder Research",
    "home.toolkit.card4_desc_factual": (
        "Hand-built research on selected compounders &mdash; a decade of "
        "reported earnings, four fair-value models, and documented company "
        "histories."
    ),
    "home.toolkit.card4_desc_signal": (
        "Hand-built, Buffett/Munger-style research on selected compounders "
        "&mdash; a decade of earnings, four fair-value methods, and written "
        "judgment on every business."
    ),
    "home.toolkit.card5_title": "My Portfolio",
    "home.toolkit.card5_desc_factual": (
        "Track what you actually own against the price and fundamentals on "
        "the day you bought &mdash; private to your signed-in account, "
        "sign-in required."
    ),
    "home.toolkit.card5_desc_signal": (
        "Add what you actually own and lock in the day-you-bought baseline "
        "&mdash; private to your signed-in account only, sign-in required."
    ),

    # Part 5 (home tiles, Option C): the 4-tile grid that replaces the old
    # 5-card sdd-cards5 row above (Deep Dive dropped - it's reached from the
    # hero search box instead). Each tile pairs this fixed copy with a
    # LIVE stat line computed from local data at render time (see
    # _home_research_stat / _home_scanner_stat / _home_portfolio_tab_count
    # in app.py) - {count}/{latest}/{universes} are .format() kwargs, never
    # hardcoded here, so a stat can never go stale the way the old "8 tools
    # inside" mock number already had (Portfolio has grown to 9 tabs).
    "home.tiles.free_badge": "FREE",
    "home.tiles.deepdive_title": "Deep Dive",
    "home.tiles.deepdive_desc": (
        "Any ticker, the full workup &mdash; valuation, quality, moat, "
        "psychology, alerts."
    ),
    "home.tiles.deepdive_stat": "{count} tickers covered",
    "home.tiles.research_title": "Hand-built Research",
    "home.tiles.research_desc": (
        "One company at a time, weeks each &mdash; thesis, valuation and "
        "verdict written out in full."
    ),
    "home.tiles.research_stat": "{count} companies &middot; latest: {latest}",
    "home.tiles.scanner_title": "Stock Scanner",
    "home.tiles.scanner_desc": (
        "Every stock scored nightly on value, quality and moat &mdash; "
        "sortable, filterable, exportable."
    ),
    "home.tiles.scanner_stat": "{count} stocks &middot; {universes} universes",
    "home.tiles.compare_title": "Compare",
    "home.tiles.compare_desc": (
        "Two or more tickers lined up on identical calculations &mdash; "
        "valuation, quality, moat &mdash; as colour-coded data."
    ),
    "home.tiles.portfolio_title": "My Portfolio",
    "home.tiles.portfolio_desc": (
        "Your holdings health-checked nightly &mdash; income, ETFs, stress "
        "test, AI watchdog."
    ),
    "home.tiles.portfolio_stat": "{count} tools inside",
    # Part 18: Tools joins the toolkit row as a sixth tile, after My
    # Portfolio. Sign-in required for all of Tools per the owner's
    # Amendment to Part 18 (6 Sep) - "FREE" alone would overclaim, so
    # this tile (and the home banner) get their own "FREE · SIGN IN"
    # badge rather than reusing home.tiles.free_badge.
    "home.tiles.tools_title": "Money Tools",
    "home.tiles.tools_desc": (
        "Free calculators &mdash; starting with the Budget Planner: your "
        "family budget in a minute, then what those savings become "
        "invested in an index fund."
    ),
    "home.tiles.tools_stat": "{count} tool &middot; more coming",
    "home.tiles.free_signin_badge": "FREE &middot; SIGN IN",
    "home.banner.new_badge": "NEW &middot; FREE &middot; SIGN IN",

    # Part 18: home banner promoting the Budget Planner specifically,
    # between the hero/mood area and the toolkit row. The mini teaser
    # (money in/out) computes the SAME 10y headline the full tool page
    # would for the same two numbers - see app.py's
    # _render_tools_home_banner docstring for the shared-maths note.
    "home.banner.tools_title": "\U0001F4B8 What's your monthly budget worth in 10 years?",
    "home.banner.tools_pitch": (
        "Type your family budget in a minute and see savings $/mo and "
        "$/yr &mdash; then what those savings would become if invested "
        "in a plain index fund instead of left in the bank."
    ),
    "home.banner.money_in_label": "Money in / month",
    "home.banner.money_out_label": "Money out / month",
    "home.banner.headline_10y": "In 10 years, {index} history &#8776; {amount}",
    "home.banner.headline_empty": "Type money in/out to see the 10-year figure.",
    "home.banner.build_plan_button": "Build my full plan &rarr;",
    "home.banner.tools_cta": "Build my full plan &rarr;",
    "home.banner.tools_cap": "free tool &middot; takes 2 minutes",

    # Home bands rework (owner-approved Option B, mocks/banner_options_
    # mock.html): the banner above is now a rotating spotlight over all
    # THREE real Money Tools rather than permanently promoting the Budget
    # Planner alone (its own copy above is unchanged and reused verbatim
    # when it's the one featured). The Toll never appears here - it's a
    # My Portfolio service (home.portfolio_band.* below), per the mock's
    # own correction. Only the Budget Planner variant had a fully-drawn
    # mock example; Utilities/Cash-vs-Offset copy below is new, written to
    # match that example's voice - flagged for the owner's own review.
    "home.banner.spotlight_kicker": "MONEY TOOLS &middot; {n} OF 4",
    "home.banner.utilities_title": "⚡ What's your power bill really costing you?",
    "home.banner.utilities_pitch": (
        "Scan the bill &mdash; we check every generally-available plan for "
        "your postcode against your own usage, and show the saving invested."
    ),
    "home.banner.utilities_cta": "Check my bill &rarr;",
    "home.banner.utilities_cap": "first check free &middot; sign in",
    "home.banner.debt_recycling_title": "\U0001F4B0 Invest the cash, offset it, or borrow to invest?",
    "home.banner.debt_recycling_pitch": (
        "All four structures priced after tax, with the break-evens &mdash; "
        "so you can see which one actually wins."
    ),
    "home.banner.debt_recycling_cta": "Price the decision &rarr;",
    "home.banner.debt_recycling_cap": "free with an account",
    "home.banner.super_title": "\U0001F3E6 Is that extra salary sacrifice actually worth it?",
    "home.banner.super_pitch": (
        "Project your super balance with and without extra contributions, "
        "the tax wedge, and the concessional cap &mdash; before you change a thing."
    ),
    "home.banner.super_cta": "Project my super &rarr;",
    "home.banner.super_cap": "free with an account",

    # Home bands rework: the NEW 💼 My Portfolio services band, its own
    # rotating spotlight over 4 of the 10 tabs inside My Portfolio -
    # purple-accented per the mock, sitting after Tonight's top 5 and
    # before the blog row on the home page (see page_home() for the exact
    # placement). footer/footer_link render as one persistent line under
    # every rotation (not part of the spotlight itself).
    "home.portfolio_band.spotlight_kicker": "MY PORTFOLIO &middot; {n} OF 4",
    "home.portfolio_band.badge": "FREE WITH AN ACCOUNT",
    "home.portfolio_band.stress_test_title": "\U0001F9EA What would the GFC do to your mix?",
    "home.portfolio_band.stress_test_pitch": (
        "Your exact mix replayed through the GFC, COVID and the 2022 rate "
        "shock &mdash; plus a 5,000-run simulation."
    ),
    "home.portfolio_band.stress_test_cta": "Stress it &rarr;",
    "home.portfolio_band.toll_title": "\U0001FA99 Thinking of selling to buy something better?",
    "home.portfolio_band.toll_pitch": (
        "See the tax toll of switching, and whether it clears its own "
        "hurdle before you touch a thing."
    ),
    "home.portfolio_band.toll_cta": "Price a switch &rarr;",
    "home.portfolio_band.income_title": "\U0001F4B0 What does your portfolio really pay you?",
    "home.portfolio_band.income_pitch": (
        "Every dividend, grossed up with franking credits &mdash; the "
        "income before and after tax."
    ),
    "home.portfolio_band.income_cta": "See my income &rarr;",
    "home.portfolio_band.etfs_title": "\U0001F9FA What's actually inside your funds?",
    "home.portfolio_band.etfs_pitch": (
        "Holdings, fees, and overlaps with your direct stocks, plus a "
        "what-if projector."
    ),
    "home.portfolio_band.etfs_cta": "Look through &rarr;",
    "home.portfolio_band.footer": (
        "&hellip;plus nightly health checks, the AI watchdog, alerts and "
        "progress tracking &mdash; {n} tools inside &middot; {link}"
    ),
    "home.portfolio_band.footer_link": "Open My Portfolio &rarr;",

    # Part 18: the 🧰 Tools hub page itself and the Budget Planner, its
    # first (and today, only) registered tool. Sign-in required for all
    # of Tools per the Amendment to Part 18 (6 Sep) - tools.signin_prompt
    # is the amendment's own verbatim copy.
    "tools.page_title": "\U0001F4B0 Money Tools",
    # Part 45: repurposed for the Option A hub tagline (was "Free
    # calculators, sign in to use." - stale once the hub shows its own
    # cards + the account bar already shows sign-in state). Verbatim from
    # money_tools_landing_options_mock.html's Option A frame. A literal
    # "-" (not an &mdash; entity) - this string is passed through
    # html.escape() before going into raw HTML (see _render_tools_hub),
    # and html.escape() would double-encode an entity into visible
    # "&mdash;" text - same reasoning as portfolio.switcher.*'s literal
    # "·" elsewhere in this file.
    # RESTORED 19 Sep 2026 (grid-fix follow-up): the "and property" wording
    # below was silently reverted by Commit E (18 Sep 2026, FAQ/schema
    # commit) - that commit edited a stale local copy of i18n.py from
    # before this line was ever updated, so writing it back overwrote the
    # real file with the old four-tool wording while genuinely adding its
    # own new FAQ keys elsewhere in this file. Re-applied verbatim; see
    # this task's own report for the root cause.
    "tools.page_subtitle": "Free calculators for the money around your investing — budget, bills, offset, super, property and currency. Described calculations from your own inputs, never advice.",
    # Part 45: repurposed for the Option C (signed-out) hub tagline (was
    # the old single-line "sign in to use" info text this replaces).
    # Verbatim from the mock's Option C frame. Literal "—", same
    # html.escape() reasoning as tools.page_subtitle above.
    # Grid-fix follow-up (19 Sep 2026): "Four" -> "Five" - tool #5
    # (Property vs S&P 500) shipped 18 Sep and this signed-out tagline
    # was never updated to match, unlike tools.page_subtitle just above
    # (which the same day's grid-fix commit, 585b2ec, DID update -
    # this specific line was the one genuinely missed). Kept the
    # existing short CTA-line voice/length rather than expanding it into
    # a full category list - the "budget, bills, offset, super and
    # property" phrasing already exists just above; flagged in the
    # report in case the longer form is wanted here too.
    "tools.signin_prompt": "Five free calculators — free account, no card, no spam.",
    "tools.registry_stat": "{count} tool &middot; more coming",
    # TASK 60 (15 Nov 2026): the sign-in wall's own prompt, shown on
    # every gated page once SIGNIN_WALL_LIVE is on, in the same CTA
    # style as the Money Tools hub's signed-out landing just above.
    "signin_wall.prompt": "Sign in to see this.",
    "signin_wall.free_note": "Sign-in is free — no card, no spam.",
    # Currency Risk hub tile (25 Sep 2026, owner-approved mock,
    # "currency_tile_mock_1.html"): the sixth Money Tools card - built
    # separately from TOOLS_REGISTRY's own _TOOLS_HUB_CARD_COPY dict
    # since this tile is never gated/deep-linked like the other five
    # (see _currency_risk_hub_card_html()'s own docstring). Replaces the
    # old "tools.currency_risk_link" caption-line key, now removed.
    "tools.hub.currency_risk_title": "Currency Risk",
    "tools.hub.currency_risk_badge": "FREE · NO SIGN-IN",
    "tools.hub.currency_risk_blurb": (
        "How much your currency — not your stocks — can move an unhedged "
        "position. 10-year view, average, volatility, and your position "
        "in dollars."
    ),
    "tools.hub.currency_risk_teaser": (
        'e.g. AUD at the 31st percentile of its decade → reversion ≈ '
        '<b style="color:#fb7185">−4.9%</b> on USD holdings'
    ),
    # Fix round 10 #1: per-tool error card - shown in place of a tool
    # whose render raised an exception, so one broken tool doesn't take
    # the whole Tools page down; the other tabs keep working.
    "tools.tool_error": "{tool} hit an error and couldn't load &mdash; the other tools still work. It's been logged; please try again shortly.",

    # Part 45 (Money Tools landing rework, Options A + C): per-tool hub
    # card copy (blurb + a STATIC "e.g." teaser, never computed - see
    # _tools_hub_cards_html's own comment) plus the two Option C CTAs.
    # Verbatim from money_tools_landing_options_mock.html. Blurbs use
    # literal "—"/"·" (html.escape()'d before insertion, like
    # tools.page_subtitle above); teasers are inserted RAW (never
    # escaped - they carry an intentional <b> around the headline figure,
    # exactly the mock's own markup), so entities or literal characters
    # render identically there - literal characters used throughout for
    # one consistent convention.
    "tools.hub.budget_planner_blurb": "Type a family budget in a minute — see savings /mo and /yr, and what they'd become invested.",
    "tools.hub.budget_planner_teaser": 'e.g. <b>$1,240/mo</b> spare → <b>$214k</b> in 10y at index returns',
    "tools.hub.utilities_blurb": "Upload a bill photo — pay only for what you use? Rates checked against typical deals.",
    "tools.hub.utilities_teaser": "reads the bill in-memory · nothing stored",
    "tools.hub.debt_recycling_blurb": "Where a lump sum works hardest: offset the mortgage, invest it, or recycle debt.",
    "tools.hub.debt_recycling_teaser": 'e.g. offset saves <b>$3.1k/yr</b> at 6.1% — after-tax',
    "tools.hub.super_blurb": "Balance at retirement, with and without extra salary sacrifice — caps checked.",
    "tools.hub.super_teaser": 'e.g. +$200/mo sacrifice → <b>+$96k</b> at 60',
    "tools.hub.property_vs_index_blurb": "Buy an investment property, or put the same cash in the S&P 500? Both after tax, plus the break-even rent.",
    # Commit C follow-up (21 Sep 2026): {property}/{index} placeholders,
    # not a hardcoded pair - Commit B (real AU bracket tax) changed what
    # the tool's own defaults actually produce, and this card kept
    # advertising the OLD flat-tax figures ($328k/$300k) until this
    # commit. Filled in from property_vs_index_engine.run() on defaults
    # (app.py's _pvi_hub_teaser_amounts()) - the card can never drift
    # out of sync with the engine again.
    "tools.hub.property_vs_index_teaser": 'e.g. $300k cash + $700k loan → <b>+{property}</b> property vs <b>+{index}</b> index over 10y',
    "tools.hub.signin_cta": "Sign in free to use them",

    "tools.budget.title": "Budget Planner",
    "tools.budget.subtitle": (
        "Type a family budget in a minute, see savings $/mo and $/yr, "
        "then what those savings would have become invested in a plain "
        "index fund &mdash; plus what each expense category costs in "
        "forgone compounding. Educational, never advice."
    ),
    "tools.budget.money_in": "Money in / month",
    "tools.budget.categories_kicker": "Money out &mdash; skip whatever doesn't apply",
    "tools.budget.cat.mortgage": "Mortgage / rent",
    "tools.budget.cat.transport": "Transport (car, petrol, fares)",
    "tools.budget.cat.food": "Food &amp; groceries",
    "tools.budget.cat.utilities": "Utilities (power, water, internet, phone)",
    "tools.budget.cat.insurance": "Insurances",
    "tools.budget.cat.health": "Health",
    "tools.budget.cat.education": "School / childcare",
    "tools.budget.cat.subscriptions": "Subscriptions",
    "tools.budget.cat.fun": "Fun, eating out, hobbies",
    "tools.budget.cat.other": "Everything else",
    "tools.budget.results_kicker": "Live results",
    "tools.budget.results_in": "Money in",
    "tools.budget.results_out": "Money out",
    "tools.budget.results_savings_month": "Savings $/mo",
    "tools.budget.results_savings_year": "Savings $/yr",
    "tools.budget.results_rate": "Savings rate",
    "tools.budget.compounding_note": (
        "Every line shows what that spending would compound to if "
        "invested instead &mdash; not to say stop living, but to price "
        "the trade."
    ),
    "tools.budget.category_stat": "{years}y invested &#8776; {amount}",
    "tools.budget.projection_title": "\U0001F4C8 If those savings were invested&hellip;",
    "tools.budget.index_us": "\U0001F1FA\U0001F1F8 S&amp;P 500",
    "tools.budget.index_au": "\U0001F1E6\U0001F1FA ASX 200",
    "tools.budget.years_label": "Years",
    # Fix round 10 #5: the horizon used to render as a bare number with
    # no calendar context ("10 years" with no indication of WHICH year
    # that lands on) - this caption gives the real target calendar year,
    # computed live from today's date every render (never a stored/
    # cached value), and the chart's x-axis switches from 0..N to real
    # calendar years to match.
    "tools.budget.horizon_headline": "in {years} years ({year})",
    "tools.budget.chart_year_axis": "Year",
    "tools.budget.figure_cautious_label": "Cautious &middot; 6%/yr",
    "tools.budget.figure_historical_label": "{index} history &middot; {rate}/yr",
    "tools.budget.figure_deposits_label": "Deposits alone &middot; no growth",
    "tools.budget.assumption_note": (
        "At the {index}'s &#126;{rate}/yr historical average total "
        "return (dividends reinvested), before tax and fund fees. "
        "History, not a prediction."
    ),
    "tools.budget.disclaimer": (
        "A described calculation from historical index returns &mdash; "
        "markets fall too; the past average is not a prediction or "
        "advice. Educational only."
    ),
    "tools.budget.saved_note": "Saved automatically to your account.",
    "tools.budget.chart_invested": "Invested",
    "tools.budget.chart_saved": "Just saved",

    # TASK 8 (Director, 17 Oct 2026, "custom budget categories"): the
    # Plan tab's own "Add a category" control + rename/hide list,
    # below the preset+custom money-out inputs.
    "tools.budget.manage_categories_expander": "Manage your categories",
    "tools.budget.manage_categories_heading": "Your custom categories",
    "tools.budget.rename_category_label": "Category name",
    "tools.budget.rename_category_button": "Rename",
    "tools.budget.hide_category_button": "Hide",
    "tools.budget.category_renamed_toast": "Renamed.",
    "tools.budget.category_hidden_toast": "Hidden.",
    "tools.budget.add_category_label": "Add a category",
    "tools.budget.add_category_name_label": "Category name",
    "tools.budget.add_category_icon_label": "Emoji (optional)",
    "tools.budget.add_category_button": "Add",
    "tools.budget.category_added_toast": "Added.",
    "tools.budget.add_category_error_label_required": "Enter a name.",
    "tools.budget.add_category_error_label_too_long": "Keep the name under 30 characters.",
    "tools.budget.add_category_error_duplicate": "You already have a category with that name.",
    "tools.budget.add_category_error_limit_reached": "You can have up to 10 custom categories - hide one to add another.",
    "tools.budget.add_category_error_no_email": "Sign in to add a category.",
    "tools.budget.add_category_error_not_found": "That category no longer exists.",

    # instruction_budget_ledger.md (9 Oct 2026, Director-directed,
    # behind LEDGER_LIVE): the spending ledger - Plan/Ledger/Insights
    # sub-tabs inside the Budget Planner tool.
    "tools.budget.tab_plan": "Plan",
    "tools.budget.tab_ledger": "Ledger",
    "tools.budget.tab_insights": "Insights",
    "tools.budget.ledger.month_label": "Month",
    "tools.budget.ledger.grid_date": "Date",
    "tools.budget.ledger.grid_what": "What",
    "tools.budget.ledger.grid_category": "Category",
    "tools.budget.ledger.grid_amount": "Amount",
    "tools.budget.ledger.amount_help": "Use a minus for a refund.",
    "tools.budget.ledger.save_button": "Save",
    "tools.budget.ledger.unsaved_changes": "{n} unsaved changes",
    "tools.budget.ledger.saved_toast": "Saved.",
    "tools.budget.ledger.export_csv": "Export CSV",
    "tools.budget.ledger.empty_month": (
        "Nothing logged for {month} yet. Type below or import from your bank."
    ),
    "tools.budget.ledger.error_heading": "Couldn't save - please fix these rows:",
    "tools.budget.ledger.error_date_out_of_month": (
        "Row {row}: the date must be inside {month}."
    ),
    "tools.budget.ledger.error_date_missing": "Row {row}: a date is required.",
    "tools.budget.ledger.error_what_too_long": (
        "Row {row}: \"What\" must be 80 characters or fewer."
    ),
    "tools.budget.ledger.error_amount_required": (
        "Row {row}: an amount is required and can't be zero."
    ),
    "tools.budget.ledger.delete_all_expander": "Delete all my ledger data",
    "tools.budget.ledger.delete_all_warning": (
        "This permanently deletes every row you've ever logged or imported "
        "for this account. This can't be undone."
    ),
    "tools.budget.ledger.delete_all_button": "Delete all my ledger data",
    "tools.budget.ledger.delete_all_confirm": "Yes, delete everything",
    "tools.budget.ledger.delete_all_cancel": "Cancel",
    "tools.budget.ledger.delete_all_done": "All your ledger data has been deleted.",
    "tools.budget.ledger.category_removed": "(category removed)",
    "tools.budget.ledger.tile_spent_label": "Spent so far",
    "tools.budget.ledger.tile_spent_of_plan": "of {plan} planned",
    "tools.budget.ledger.tile_left_label": "Left to spend",
    "tools.budget.ledger.tile_left_over": "{amount} over",
    "tools.budget.ledger.tile_safe_label": "Safe to spend per day",
    "tools.budget.ledger.tile_safe_at_plan": "already at plan",
    "tools.budget.ledger.tile_safe_days_left": "{days} days left, bills included",
    "tools.budget.ledger.tile_proj_label": "On current pace, month ends",
    "tools.budget.ledger.tile_proj_over": "{amount} over plan",
    "tools.budget.ledger.tile_proj_under": "{amount} under plan",
    "tools.budget.ledger.tile_proj_needs_data": "needs a few days of data",
    "tools.budget.ledger.is_bill_expander": "Which categories are bills?",
    "tools.budget.ledger.is_bill_checkbox": "is a bill",
    "tools.budget.ledger.pace_chart_heading": "Pace this month",
    "tools.budget.ledger.pace_actual": "Actual",
    "tools.budget.ledger.pace_pace": "Pace",
    "tools.budget.ledger.pace_projection": "Projection",
    "tools.budget.ledger.pace_plan_line": "Plan",
    "tools.budget.ledger.category_chart_heading": "By category",
    "tools.budget.ledger.category_chart_no_data": "No spending logged yet this month.",
    "tools.budget.ledger.category_of_plan": "{spent} of {plan}",
    "tools.budget.ledger.category_over": "&#9650; {amount} over",
    "tools.budget.ledger.category_no_plan": "no plan",
    "tools.budget.ledger.bills_line": "{category} {spent} of {plan}",
    "tools.budget.ledger.insights_heading": "Last 6 months",
    "tools.budget.ledger.insights_caption": "Compared with your current plan.",
    "tools.budget.ledger.insights_no_data": "no data",
    "tools.budget.ledger.insights_so_far": "{month} (so far)",
    "tools.budget.ledger.insights_over_plan_tooltip": "over plan",
    "tools.budget.ledger.insights_plan_line": "Plan",
    "tools.budget.ledger.import_expander": "Import from bank",
    "tools.budget.ledger.import_uploader_label": "Upload a CSV from your bank",
    "tools.budget.ledger.import_unrecognised": (
        "This file layout isn't recognised yet (found {cols} columns)."
    ),
    "tools.budget.ledger.import_header_rows_read": "Rows read: {n}",
    "tools.budget.ledger.import_header_date_range": "Dates: {from_} to {to_}",
    "tools.budget.ledger.import_header_already": "Already imported: {n}",
    "tools.budget.ledger.import_header_repayments": "Card repayments: {n}",
    "tools.budget.ledger.import_header_needs_you": "Needs you: {n}",
    "tools.budget.ledger.import_filter_all": "All new",
    "tools.budget.ledger.import_filter_needs_you": "Needs you",
    "tools.budget.ledger.import_filter_suggested": "Suggested",
    "tools.budget.ledger.import_why_col": "Why",
    "tools.budget.ledger.import_needs_you_placeholder": "— needs you —",
    "tools.budget.ledger.import_repayment_note": "card repayment, not counted",
    "tools.budget.ledger.import_remember_rules": "Remember my category changes as rules",
    "tools.budget.ledger.import_save_button": "Save {n} rows",
    "tools.budget.ledger.import_saved_toast": "Imported.",
    "tools.budget.ledger.import_possible_dup": "possible duplicate of a typed entry",
    "common.month.1": "January", "common.month.2": "February", "common.month.3": "March",
    "common.month.4": "April", "common.month.5": "May", "common.month.6": "June",
    "common.month.7": "July", "common.month.8": "August", "common.month.9": "September",
    "common.month.10": "October", "common.month.11": "November", "common.month.12": "December",

    # Mega-batch Part 20: tool #2 in the Tools registry, "Cash vs Offset
    # vs Borrow" - the debt-recycling decision tool. See
    # debt_recycling_engine.py's own module docstring for the maths this
    # UI text describes.
    "tools.debt_recycling.title": "Cash vs Offset vs Borrow",
    "tools.debt_recycling.subtitle": (
        "You have cash and a mortgage. Leave it in the offset, invest it, "
        "borrow to invest, or both? Described calculations only — "
        "never a recommendation."
    ),
    "tools.debt_recycling.country_au": "\U0001F1E6\U0001F1FA Australia",
    "tools.debt_recycling.country_us": "\U0001F1FA\U0001F1F8 United States",
    "tools.debt_recycling.inputs_kicker": "Your numbers",
    "tools.debt_recycling.cash_label": "Cash available",
    "tools.debt_recycling.mortgage_rate_label": "Mortgage rate",
    "tools.debt_recycling.loan_rate_label": "Investment loan rate",
    "tools.debt_recycling.tax_rate_label": "Marginal tax rate",
    "tools.debt_recycling.tax_rate_medicare_note": (
        "Include the Medicare levy in this figure — e.g. 32.5% + 2% "
        "Medicare = 34.5%."
    ),
    "tools.debt_recycling.horizon_label": "Horizon (years)",
    "tools.debt_recycling.inv1_kicker": "Investment 1",
    "tools.debt_recycling.inv2_kicker": "Investment 2 (Scenario D only)",
    "tools.debt_recycling.inv2_ghost_title": "Add a second investment",
    "tools.debt_recycling.inv2_ghost_sub": "Unlocks Scenario D — borrow AND invest the cash too",
    "tools.debt_recycling.inv2_ghost_button": "+ Add a second investment",
    "tools.debt_recycling.income_pct_label": "Income return (yield)",
    "tools.debt_recycling.growth_pct_label": "Growth return (capital)",
    "tools.debt_recycling.franked_pct_label": "% of income fully franked",
    "tools.debt_recycling.ltcg_rate_label": "Long-term capital-gains rate",
    "tools.debt_recycling.us_baseline_label": "If cash isn't invested or borrowed against, it goes to:",
    "tools.debt_recycling.us_baseline_mortgage_extra": "Extra mortgage principal (tax-free)",
    "tools.debt_recycling.us_baseline_hys": "High-yield savings (taxable)",
    "tools.debt_recycling.hys_rate_label": "High-yield savings rate",
    "tools.debt_recycling.pick_index_caption": (
        "Not sure what to type? Pick a historical index average instead of guessing."
    ),
    "tools.debt_recycling.pick_index_sp500": "\U0001F1FA\U0001F1F8 S&amp;P 500 history (10%/yr)",
    "tools.debt_recycling.pick_index_asx200": "\U0001F1E6\U0001F1FA ASX 200 history (9%/yr)",
    "tools.debt_recycling.pick_index_apply_inv1": "Use for Investment 1",
    "tools.debt_recycling.pick_index_apply_inv2": "Use for Investment 2",

    "tools.debt_recycling.scenario_a_name_offset": "Leave it in the offset",
    "tools.debt_recycling.scenario_a_name_mortgage_extra": "Extra mortgage payments",
    "tools.debt_recycling.scenario_a_name_hys": "High-yield savings",
    "tools.debt_recycling.scenario_b_name": "Invest the cash directly",
    "tools.debt_recycling.scenario_c_name_au": "Debt recycle",
    "tools.debt_recycling.scenario_c_name_us": "Borrow to invest",
    "tools.debt_recycling.scenario_d_name": "Borrow AND invest the cash too",
    "tools.debt_recycling.badge_guaranteed": "GUARANTEED",
    "tools.debt_recycling.badge_market_risk": "MARKET RISK",
    "tools.debt_recycling.badge_debt": "DEBT",
    "tools.debt_recycling.badge_double_risk": "DOUBLE RISK",
    "tools.debt_recycling.headline_label": "After-tax gain over {years}y",
    "tools.debt_recycling.winner_pill": "\U0001F3C6 Best on these numbers",
    "tools.debt_recycling.baseline_caption": "The baseline every option must beat.",
    "tools.debt_recycling.comp_tax_free_return": "Interest avoided (tax-free)",
    "tools.debt_recycling.comp_taxable_return": "After-tax return",
    "tools.debt_recycling.comp_investment_after_tax": "Investment, after tax",
    "tools.debt_recycling.comp_investment1_after_tax": "Investment 1, after tax",
    "tools.debt_recycling.comp_investment2_after_tax": "Investment 2, after tax",
    "tools.debt_recycling.comp_mortgage_interest_forgone": "Mortgage interest forgone (informational)",
    "tools.debt_recycling.comp_offset_benefit": "Offset benefit (cash never leaves)",
    "tools.debt_recycling.comp_loan_interest_after_tax": "Loan interest, after deduction",
    "tools.debt_recycling.comp_net_vs_offset": "Net vs. leaving it in the offset",

    # Task 2 (16 Sep 2026, "show the workings" - mock:
    # dr_breakdown_mock.html) - indented breakdown/derivation lines under
    # the components above. Presentation only: every figure interpolated
    # here comes from debt_recycling_engine.py's own output or the same
    # public formula functions reused with the same inputs (see
    # _dr_income_growth_split()/_dr_sub_lines() in app.py) - the engine
    # file itself is untouched.
    "tools.debt_recycling.comp_income_breakdown_franked": (
        "— income after tax: **{amount}** ({years}y × {per_year}/yr, {franking})"
    ),
    "tools.debt_recycling.comp_growth_breakdown_au": "— capital growth after CGT discount: **{amount}**",
    "tools.debt_recycling.comp_income_breakdown_us": "— income after tax: **{amount}** ({years}y × {per_year}/yr)",
    "tools.debt_recycling.comp_growth_breakdown_us": (
        "— capital growth after long-term capital-gains tax: **{amount}**"
    ),
    "tools.debt_recycling.franking_full": "fully franked",
    "tools.debt_recycling.franking_partial": "{pct}% franked",
    "tools.debt_recycling.franking_none": "unfranked",
    "tools.debt_recycling.comp_offset_derivation": "= {cash} × {rate}% (your mortgage rate) × {years}y, simple ⓘ",
    "tools.debt_recycling.comp_offset_derivation_hys": (
        "= {cash} × {rate}% × (1−{tax}%) × {years}y, simple ⓘ"
    ),
    "tools.debt_recycling.comp_loan_derivation": (
        "= {cash} × {rate}% × {years}y = {gross}, ×(1−{tax}%) deductible"
    ),
    "tools.debt_recycling.comp_mortgage_forgone_note": (
        "already reflected in “{net_label}” below — not double-counted"
    ),

    "tools.debt_recycling.figures_add_up_title": "How these figures add up",
    "tools.debt_recycling.figures_add_up_offset": "Offset = {cash} × {rate}% × {years}y = **{amount}**",
    "tools.debt_recycling.figures_add_up_invest": "Invest = {income} income + {growth} growth = **{amount}**",
    "tools.debt_recycling.figures_add_up_recycle": (
        "Debt recycle = {offset} + {invest} − {loan} = **{amount}**"
    ),
    "tools.debt_recycling.figures_add_up_borrow_invest": (
        "Borrow+invest = {inv1} + {inv2} − {loan} = **{amount}**"
    ),
    "tools.debt_recycling.figures_add_up_net_note": "Net vs offset (any card) = its headline − {amount}",
    "tools.debt_recycling.figures_add_up_caption_au": (
        "Every term above is the live figure from your own inputs — the expander re-renders as you "
        "type. Income legs are annual after-tax income × years (paid out, not reinvested); growth "
        "legs compound and are taxed with the 50% CGT discount at your marginal rate; loan interest is "
        "interest-only, deductible at your marginal rate. Described calculations from stated inputs — "
        "not advice."
    ),
    "tools.debt_recycling.figures_add_up_caption_us": (
        "Every term above is the live figure from your own inputs — the expander re-renders as you "
        "type. Income legs are annual after-tax income × years (paid out, not reinvested); growth "
        "legs compound and are taxed at your long-term capital-gains rate (no discount); loan interest "
        "is interest-only, deductible up to that year's investment income. Described calculations from "
        "stated inputs — not advice."
    ),

    "tools.debt_recycling.hurdles_kicker": "Two hurdles, shown as numbers",
    "tools.debt_recycling.hurdle1_label": "Pre-tax return needed to beat the offset",
    "tools.debt_recycling.hurdle2_label": "After-tax return needed to beat the loan",
    "tools.debt_recycling.hurdle_us_hys_label": "After-tax return needed to beat the savings rate",
    "tools.debt_recycling.hurdle_note": (
        "Simple, slightly conservative headline figures — a real, franked/"
        "discounted position usually beats these by a little, never by less."
    ),

    "tools.debt_recycling.split_title": "\U0001F3DA️ Or split it — how much stays guarding the mortgage?",
    "tools.debt_recycling.split_caption": (
        "The slider is a risk dial, not an optimiser — it prices caution "
        "instead of guessing it. Above the hurdle, more invested means more "
        "expected gain; there's no magic middle."
    ),
    "tools.debt_recycling.split_col_split": "Split",
    "tools.debt_recycling.split_col_expected": "Expected gain",
    "tools.debt_recycling.split_col_bad_decade": "Bad-decade gain",
    "tools.debt_recycling.split_col_floor": "Guaranteed floor",
    "tools.debt_recycling.pessimistic_rate_label": "Bad-decade rate (both income & growth)",

    "tools.debt_recycling.visuals_kicker": "See it play out",
    "tools.debt_recycling.race_chart_title": "\U0001F3C1 Race chart",
    "tools.debt_recycling.race_chart_caption": "All four scenarios' after-tax position, year by year.",
    "tools.debt_recycling.race_chart_pessimistic_toggle": "Re-run at the bad-decade rate",
    "tools.debt_recycling.ranking_chart_title": "\U0001F3C6 Ranking",
    "tools.debt_recycling.ranking_chart_caption": "Net gain vs. leaving it in the offset, on today's numbers.",
    "tools.debt_recycling.breakeven_chart_title": "⚖️ Break-even crossings",
    "tools.debt_recycling.breakeven_chart_caption": (
        "Outcome vs. assumed return — where B/C/D's curves cross A's flat "
        "guaranteed line, marked at your own assumed return."
    ),
    "tools.debt_recycling.waterfall_chart_title": "\U0001F4A7 Waterfall",
    "tools.debt_recycling.waterfall_chart_caption": "Gross return − tax − loan interest + deduction = net.",
    "tools.debt_recycling.waterfall_scenario_label": "Scenario",
    "tools.debt_recycling.waterfall_gross": "Gross return",
    "tools.debt_recycling.waterfall_tax": "Tax",
    "tools.debt_recycling.waterfall_loan_interest": "Loan interest",
    "tools.debt_recycling.waterfall_deduction": "Deduction",
    "tools.debt_recycling.waterfall_net": "Net",

    "tools.debt_recycling.bottomline_title": "The bottom line",
    "tools.debt_recycling.bottomline_leader": (
        "On these numbers, **{leader}** comes out ahead over {years} years, "
        "by ${margin} after tax."
    ),
    "tools.debt_recycling.bottomline_hurdle": (
        "A {rate}% investment return “beats the mortgage” in "
        "isolation, but still needs to clear {hurdle}% pre-tax to make "
        "leaving the offset worthwhile once tax is counted."
    ),
    "tools.debt_recycling.bottomline_margin_thin": (
        "That margin is thin next to the extra risk being carried — a "
        "small miss on the assumed return could flip the ranking."
    ),
    "tools.debt_recycling.bottomline_margin_wide": (
        "That margin is wide enough to survive a real miss on the assumed "
        "return, though the risk is still real, not zero."
    ),
    "tools.debt_recycling.bottomline_flip": (
        "Flips if: the investment underperforms the assumed return, the "
        "mortgage or loan rate rises, or the position needs to be sold "
        "earlier than the horizon assumed here."
    ),
    "tools.debt_recycling.risk_chip_assumptions": "Assumes today's rates hold — the offset is contractual, the investment return is not",
    "tools.debt_recycling.risk_chip_leverage": "C and D use leverage — D holds two positions at once",
    "tools.debt_recycling.risk_chip_purpose_rules_au": "AU loan-splitting and purpose rules apply — get this structured correctly from day one",
    "tools.debt_recycling.risk_chip_purpose_rules_us": "US HELOC/margin rules differ from a standard mortgage — check your lender's terms",
    "tools.debt_recycling.risk_chip_not_advice": "Not a recommendation and not personal tax advice — confirm the structure with your accountant before doing anything",

    "tools.debt_recycling.simplifications_kicker": "ⓘ Simplifications used here",
    "tools.debt_recycling.simplifications_au": (
        "Franking assumes a 30% company tax rate. The 50% CGT discount is "
        "applied to every horizon here (all are 5y+). Loan interest is fully "
        "deductible, uncapped. The two hurdle figures use a single blended-"
        "tax approximation, not your exact income/growth/franking mix."
    ),
    "tools.debt_recycling.simplifications_us": (
        "No franking. Growth is taxed at your own long-term capital-gains "
        "rate, no discount. Loan interest is deductible only up to that "
        "year's own investment income, with no carry-forward of any unused "
        "amount. The two hurdle figures use a single blended-tax "
        "approximation, not your exact income/growth mix."
    ),
    "tools.debt_recycling.save_button": "Save this scenario",
    "tools.debt_recycling.saved_note": "Saved to your account — come back any time to pick up where you left off.",
    "tools.debt_recycling.save_confirm": "Scenario saved.",

    # Part 42 (13 Sep 2026): 🏦 Super & Retirement projector, tool #4
    # (Insurance is currently hidden from the registry — see TOOLS_
    # REGISTRY's own comment in app.py). AU-only v1: super_engine.py's
    # own module docstring has every rate/cap/threshold source note.
    "tools.super.title": "\U0001F3E6 Super & Retirement projector",
    "tools.super.subtitle": (
        "Project your super balance to retirement, with and without extra "
        "salary sacrifice — the tax wedge, the concessional cap, and the "
        "gap between the two paths. Described calculations only — never a "
        "recommendation."
    ),
    "tools.super.country_au": "\U0001F1E6\U0001F1FA Australia",
    "tools.super.country_us": "\U0001F1FA\U0001F1F8 United States",
    "tools.super.us_placeholder": "Australian super only for now — a 401(k) version is planned.",
    "tools.super.inputs_kicker": "Your numbers",
    "tools.super.age_label": "Your age",
    "tools.super.retirement_age_label": "Retirement age",
    "tools.super.preservation_note": (
        "Your preservation age — the earliest you can generally access super — "
        "is 60. This projector doesn't stop you entering an earlier age, but "
        "you won't actually be able to draw on the balance until then."
    ),
    "tools.super.balance_label": "Current super balance",
    "tools.super.salary_label": "Salary (before tax)",
    "tools.super.sacrifice_label": "Extra salary sacrifice ($/mo)",
    "tools.super.return_label": "Return assumption (%/yr)",
    "tools.super.marginal_rate_label": "Your marginal tax rate (%)",
    # Part 46.3 (13 Sep 2026): help caption for the marginal-rate input,
    # shown alongside the lowered default (32.0 = current 30% bracket +
    # 2% Medicare levy, was the pre-2024 32.5% bracket).
    "tools.super.marginal_rate_help": "Your bracket rate + 2% Medicare levy",
    "tools.super.chart_caption": "Balance at age {age} — from {balance_baseline} without extra sacrifice to {balance_with_sacrifice} with it",
    "tools.super.delta_caption": "The extra {sacrifice}/mo is worth ≈{delta} at retirement",
    # Part 46.4 (13 Sep 2026, owner-reported: "SG only" read as jargon on
    # the chart legend) - SG (Superannuation Guarantee) is the employer's
    # compulsory contribution, so this names that plainly while keeping
    # the acronym for anyone who already knows it.
    "tools.super.label_baseline": "Employer only (SG)",
    "tools.super.label_with_sacrifice": "With extra sacrifice",
    "tools.super.tax_wedge_caption": (
        "The tax wedge, stated: that {sacrifice}/mo costs you ≈{take_home} in "
        "take-home ({marginal:.0f}% marginal) but lands as {super_landing} in "
        "super (15% contributions tax) — a ≈{head_start:.0f}% head start "
        "before any returns."
    ),
    "tools.super.cap_check_ok": "⚠ Concessional cap check: you'd use {used} of the {cap} cap ✓",
    "tools.super.cap_check_warn": "⚠ Concessional cap check: you'd use {used} — over the {cap} cap by {excess}",
    "tools.super.div293_note": (
        "Your combined salary + concessional contributions (≈{combined}) is "
        "above the {threshold} Division 293 threshold — an extra 15% tax may "
        "apply on top of the standard rate; confirm with your accountant."
    ),
    "tools.super.nominal_note": "All figures are in today's (nominal) dollars — not adjusted for inflation or future wage growth.",
    "tools.super.not_advice": "Calculator outputs from stated inputs — not financial advice; super rules change.",
    "tools.super.save_button": "Save this projection",
    "tools.super.saved_note": "Saved to your account — come back any time to pick up where you left off.",
    "tools.super.save_confirm": "Projection saved.",

    # Task (18 Sep 2026): 🏠 Property vs 📈 S&P 500, tool #4 on the
    # Money Tools page (approved mock: property_vs_sp500_mock.html -
    # Option A's cards + break-even strip PLUS Option B's crossover
    # chart, chart always visible, never in an expander). Mirrors
    # debt_recycling_engine's own modelling conventions exactly - see
    # property_vs_index_engine.py's own module docstring for the full
    # formula set and every source note.
    "tools.property_vs_index.title": "🏠 Property vs 📈 S&P 500",
    "tools.property_vs_index.subtitle": (
        "Compare buying an investment property against putting the same "
        "cash into the S&P 500 — both after tax, same assumptions, plus "
        "the break-even rent where the property pays for itself. "
        "Described calculations from your inputs — never a "
        "recommendation."
    ),
    "tools.property_vs_index.inputs_kicker": "Your numbers",
    "tools.property_vs_index.cash_label": "Your cash",
    "tools.property_vs_index.loan_label": "Loan (interest-only)",
    "tools.property_vs_index.loan_rate_label": "Loan rate (%/yr, IO)",
    "tools.property_vs_index.io_period_label": "Interest-only period (yrs)",
    "tools.property_vs_index.loan_term_label": "Loan term (yrs)",
    "tools.property_vs_index.loan_term_help": (
        "Typical bank structure: a 5-year interest-only period, then "
        "principal-and-interest for the remainder of a 30-year term."
    ),
    "tools.property_vs_index.price_caption": (
        "Price = your cash + loan = {price}. Buy costs come out of your "
        "cash first — {cash} cash buys a {price} property, but only "
        "{deposit} of it is deposit once buy costs are paid."
    ),
    "tools.property_vs_index.weekly_rent_label": "Weekly rent",
    "tools.property_vs_index.vacancy_weeks_label": "Vacancy (wk/yr)",
    "tools.property_vs_index.holding_costs_label": "Holding costs ($/yr)",
    "tools.property_vs_index.holding_costs_help": (
        "Maintenance + rates + insurance + property management, one "
        "yearly number."
    ),
    "tools.property_vs_index.property_growth_label": "Property growth (%/yr)",
    # Commit A (20 Sep 2026): relabelled - capital gain and dividend
    # yield are now independent, additive inputs, not a total split
    # into two parts (property_vs_index_engine.index_price_growth_
    # rate()'s own docstring). Key names unchanged (only the displayed
    # text moved) so no other code needs to know about the relabel.
    "tools.property_vs_index.sp500_return_label": "Capital gain (%/yr)",
    "tools.property_vs_index.sp500_dividend_label": "Dividend yield (%)",
    "tools.property_vs_index.total_return_caption": "Total return {total:.1f}%",
    # Commit B (20 Sep 2026): replaces marginal_rate_label/marginal_
    # rate_help (deleted, now unused - real AU tax brackets compute the
    # rate now, not a single number you'd have to already know).
    "tools.property_vs_index.other_income_label": "Your taxable income (excluding this investment)",
    "tools.property_vs_index.other_income_help": (
        "Salary and any other taxable income, BEFORE this property or "
        "index position - used to work out which tax bracket(s) each "
        "dollar of rent, interest deduction, dividend, or capital gain "
        "actually falls in."
    ),
    "tools.property_vs_index.marginal_rate_caption": (
        "Marginal rate {rate:.0f}% ({bracket_rate:.0f}% + {medicare:.0f}% "
        "Medicare) · {tax_year} rates"
    ),
    "tools.property_vs_index.negative_gearing_honesty_caption": (
        "Assumes the rental loss is fully deductible against your other "
        "income in the year it occurs, at 2026-27 resident rates. Real "
        "outcomes vary with your structure, other deductions and any "
        "carried-forward losses. Depreciation uses simplified ATO rules; "
        "use your quantity surveyor's schedule for real figures."
    ),
    "tools.property_vs_index.years_label": "Years",
    "tools.property_vs_index.buy_costs_label": "Buy costs ($)",
    "tools.property_vs_index.buy_costs_help": (
        "Stamp duty + legals — paid out of your cash at purchase, never "
        "financed."
    ),
    # Commit U (21 Sep 2026, owner-reported): depreciation inputs - a
    # quantity surveyor's depreciation schedule, not modelled from the
    # property price (property_vs_index_engine.py's own "Depreciation"
    # module comment for the Div 43/Div 40 rules these feed).
    "tools.property_vs_index.property_type_label": "Property type",
    "tools.property_vs_index.property_type_option_new": "New build",
    "tools.property_vs_index.property_type_option_established": "Established (built after 15 Sep 1987)",
    "tools.property_vs_index.property_type_option_pre_1987": "Built before 15 Sep 1987",
    "tools.property_vs_index.building_cost_label": "Building (construction) cost, excl. land ($)",
    "tools.property_vs_index.building_cost_help": (
        "From a quantity surveyor's depreciation schedule. Land is "
        "never depreciable."
    ),
    "tools.property_vs_index.plant_value_label": "New plant & equipment value ($)",
    "tools.property_vs_index.plant_value_help": (
        "Fittings like carpets, appliances, blinds. Since 2017, "
        "second-hand fittings in an established home can't be claimed."
    ),
    "tools.property_vs_index.plant_value_caption": (
        "Diminishing value at 20%/yr, assuming a 10-year effective life."
    ),
    "tools.property_vs_index.plant_value_sale_caption": (
        "At sale, plant & equipment is assumed to sell at its written-down "
        "value — no balancing adjustment is modelled."
    ),
    "tools.property_vs_index.sell_costs_label": "Sell costs (%)",
    "tools.property_vs_index.card_property_title": "🏠 Investment property",
    "tools.property_vs_index.card_property_subtitle": "Leveraged · {price} exposure · debt",
    "tools.property_vs_index.card_index_title": "📈 S&P 500 with the same cash",
    "tools.property_vs_index.card_index_subtitle": "No debt · liquid · {cash} exposure",
    "tools.property_vs_index.winner_badge": "🏆 Ahead on these numbers",
    "tools.property_vs_index.after_tax_position_label": "After-tax position after {years}y",
    "tools.property_vs_index.line_growth_label": "Capital growth after CGT:",
    # Commit U (21 Sep 2026, owner-reported): reworded - the old text
    # ("gain taxed with 50% discount at {rate:.0f}%") read as if {rate}
    # were the tax rate applied AFTER the 50% discount already happened
    # (e.g. "23%" looking like the discounted rate), when {rate} is
    # actually the EFFECTIVE rate on the WHOLE (undiscounted) gain - the
    # dollar figures make that unambiguous instead of relying on the
    # reader parsing the sentence just right.
    "tools.property_vs_index.line_growth_sub": (
        "{price} → {future_price}; tax {tax_amount} on a {gain} gain — "
        "effective {rate:.0f}% after the 50% discount"
    ),
    # Commit U: only shown when building_cost > 0 and this property type
    # actually claims Div 43 (New build or Established-after-1987) -
    # app.py's own gate.
    "tools.property_vs_index.line_growth_cost_base_caption": (
        "Cost base reduced by {reduction} of building depreciation — "
        "adds {extra_cgt} CGT at sale."
    ),
    # Commit C (21 Sep 2026): the old flat "Rent after tax" / "Loan
    # interest after deduction" / "Holding costs after deduction" lines
    # (each with its own approximate "taxed at ~X%" caption) are
    # replaced by the RENTAL POSITION group below - one combined,
    # order-independent refund/bill line instead of three separate
    # approximate ones (task adjustment #2).
    "tools.property_vs_index.rental_position_group_label": "Rental position · {years}y",
    "tools.property_vs_index.rental_rent_label": "Rent collected",
    "tools.property_vs_index.rental_rent_sub": "{weekly_rent}/wk × {weeks} working weeks/yr",
    "tools.property_vs_index.rental_interest_label": "Loan interest",
    "tools.property_vs_index.rental_holding_label": "Holding costs",
    # Commit U (21 Sep 2026, owner-reported): "Net rental" -> "Net cash" -
    # this line is the CASH-only pretax position (rent - interest -
    # holding), now sitting right above the new non-cash Depreciation/
    # Taxable rental loss lines below it - "cash" disambiguates it from
    # "taxable", which is exactly the distinction depreciation makes real
    # for the first time on this page.
    "tools.property_vs_index.rental_net_loss_label": "Net cash loss · negatively geared",
    "tools.property_vs_index.rental_net_profit_label": "Net cash profit · positively geared",
    "tools.property_vs_index.rental_depreciation_label": "Depreciation (non-cash, tax only)",
    "tools.property_vs_index.rental_taxable_loss_label": "Taxable rental loss",
    "tools.property_vs_index.rental_taxable_profit_label": "Taxable rental profit",
    "tools.property_vs_index.rental_tax_refund_label": "Tax refunded on the loss",
    "tools.property_vs_index.rental_tax_bill_label": "Tax payable on the profit",
    "tools.property_vs_index.rental_stacking_caption": (
        "Rent, interest and holding costs are taxed first each year; in "
        "the year of sale the capital gain is stacked on top of that, "
        "not the other way round — so this refund reflects your income "
        "before the sale, every year including the last."
    ),
    "tools.property_vs_index.rental_net_cost_label": "Net cost to hold, after refund",
    "tools.property_vs_index.rental_net_profit_after_tax_label": "Net profit from holding, after tax",
    "tools.property_vs_index.trend_easing": "easing to",
    "tools.property_vs_index.trend_rising": "rising to",
    "tools.property_vs_index.trend_flat": "holding steady at",
    "tools.property_vs_index.rental_weekly_cost_caption": (
        "Costs you {after1}/week in year 1 after the refund (before the "
        "refund: {before1}/week) — {trend} {afterN}/week by year {years}."
    ),
    "tools.property_vs_index.rental_weekly_profit_caption": (
        "Pays you {after1}/week in year 1 after tax (before tax: "
        "{before1}/week) — {trend} {afterN}/week by year {years}."
    ),
    "tools.property_vs_index.year_by_year_expander_label": "Year-by-year rental position",
    "tools.property_vs_index.table_col_year": "Year",
    "tools.property_vs_index.table_col_rent": "Rent",
    "tools.property_vs_index.table_col_interest": "Interest",
    "tools.property_vs_index.table_col_holding": "Holding",
    "tools.property_vs_index.table_col_depreciation": "Depreciation",
    "tools.property_vs_index.table_col_net_position": "Net position",
    "tools.property_vs_index.table_col_tax": "Tax refund/bill",
    "tools.property_vs_index.table_col_out_of_pocket": "Out of pocket",
    "tools.property_vs_index.table_col_cost_base": "Cost base",
    "tools.property_vs_index.table_totals_row_label": "Total",
    "tools.property_vs_index.table_turns_positive_caption": "Turns positive in year {year}.",
    "tools.property_vs_index.table_stays_negative_caption": (
        "Stays negatively geared for the whole {years}-year hold on these numbers."
    ),
    "tools.property_vs_index.line_index_growth_label": "Growth after CGT:",
    # Commit U (21 Sep 2026, owner-reported): reworded to match the
    # property side's own line_growth_sub - see that key's comment for
    # why. {rate} keeps its OLD meaning here (price growth rate, e.g.
    # 7.7%) - {tax_rate} is the new effective-tax-rate-on-the-whole-gain
    # figure the old {tax} param used to carry.
    "tools.property_vs_index.line_index_growth_sub": (
        "{cash} compounding at {rate:.1f}% price growth; tax {tax_amount} "
        "on a {gain} gain — effective {tax_rate:.0f}% after the 50% discount"
    ),
    "tools.property_vs_index.line_index_dividends_label": "Dividends after tax:",
    "tools.property_vs_index.line_index_dividends_sub": (
        "{yield_pct:.1f}% yield on a growing balance, taxed once at "
        "{tax:.0f}%, paid out yearly"
    ),
    "tools.property_vs_index.break_even_label": "Break-even rent",
    "tools.property_vs_index.break_even_caption": (
        "Your rent {rent}/wk covers {coverage:.0f}% of the property's "
        "yearly cash bill (interest + holding costs, over the {weeks} "
        "weeks you actually collect rent)."
    ),
    "tools.property_vs_index.shortfall_below": "Costs you ~{amount}/wk after tax, below break-even",
    "tools.property_vs_index.shortfall_above": "Pays for itself — ~{amount}/wk ahead after tax, above break-even",
    "tools.property_vs_index.shortfall_at": "Right at break-even — the property covers its own cash costs",
    "tools.property_vs_index.weekly_cash_cost_phrase": "Costs you ~{amount}/wk after tax",
    "tools.property_vs_index.weekly_cash_surplus_phrase": "Pays for itself — ~{amount}/wk ahead after tax",
    "tools.property_vs_index.weekly_cash_even_phrase": "Right at break-even",
    "tools.property_vs_index.weekly_cash_two_phase": (
        "{io_phrase} during the IO years → {pi_phrase} once P&I starts "
        "(of which {principal}/wk is principal — that part builds "
        "equity, it isn't a cost)"
    ),
    "tools.property_vs_index.chart_crossover_label": "crossover · year {year}",
    "tools.property_vs_index.chart_no_crossover": "One side leads the whole {years} years on these numbers",
    "tools.property_vs_index.chart_property_label": "🏠 property",
    "tools.property_vs_index.chart_index_label": "📈 S&P 500",
    "tools.property_vs_index.chart_caption": (
        "Both after-tax positions if sold in that year — the crossover "
        "year is where leverage catches up (or doesn't)."
    ),
    "tools.property_vs_index.honest_caption": (
        "The property's edge here is leverage — {price} working vs "
        "{cash}. At the same growth rates without the loan, the S&P 500 "
        "wins — and leverage multiplies losses too if prices fall."
    ),
    "tools.property_vs_index.not_advice": "Described calculations from your inputs — not tax or financial advice.",
    "tools.property_vs_index.save_button": "Save this scenario",
    "tools.property_vs_index.saved_note": "Saved to your account — come back any time to pick up where you left off.",
    "tools.property_vs_index.save_confirm": "Scenario saved.",

    # Mega-batch Part 19: ⚡ Utilities bill check (Tools tool #2).
    "tools.utilities.title": "⚡ Utilities bill check",
    "tools.utilities.subtitle": "Scan or type in a bill — see if you're on the cheapest generally-available plan, and what switching could be worth invested.",
    "tools.utilities.trial_note": "Your first bill check is free.",
    "tools.utilities.checks_left_month": "{used} of {cap} checks left this month.",
    # Owner bypass, 8 Sep 2026 (see app.py's _bill_check_status()) - shown
    # instead of trial_note/checks_left_month only for the site owner's
    # own account, which never touches the trial/cap counters at all.
    "tools.utilities.unlimited_owner": "Unlimited checks on your account.",
    "tools.utilities.blocked_trial_used_paywall_off": "Your free check is used — paid plans open soon.",
    "tools.utilities.blocked_needs_subscription": "You've used your free check. An active subscription unlocks {cap} bill checks a month.",
    "tools.utilities.blocked_monthly_cap": "You've used all {cap} checks this month — more open up next month.",
    "tools.utilities.subscribe_button": "Subscribe",
    "tools.utilities.input_mode_upload": "\U0001F4F7 Upload a photo/PDF",
    "tools.utilities.input_mode_manual": "✍️ Enter it manually",
    "tools.utilities.upload_label": "Drag and drop your bill (photo or PDF, first 3 pages)",
    "tools.utilities.upload_button": "Read this bill",
    "tools.utilities.upload_privacy_note": "The image is read once in memory and never saved — only the numbers below are kept.",
    "tools.utilities.extracting_spinner": "Reading your bill…",
    "tools.utilities.extraction_failed": "Couldn't read this bill — try a clearer photo, or enter the fields below manually.",
    "tools.utilities.review_title": "What we read — check these",
    "tools.utilities.fuel_label": "Fuel type",
    "tools.utilities.fuel_electricity": "⚡ Electricity",
    "tools.utilities.fuel_gas": "\U0001F525 Gas",
    "tools.utilities.fuel_water": "\U0001F4A7 Water",
    "tools.utilities.fuel_other": "\U0001F310 Internet / mobile / other",
    "tools.utilities.postcode_label": "Postcode",
    "tools.utilities.state_label": "State",
    "tools.utilities.retailer_label": "Retailer",
    "tools.utilities.plan_name_label": "Plan name",
    "tools.utilities.billing_days_label": "Billing period (days)",
    "tools.utilities.usage_label": "Usage this period (kWh)",
    "tools.utilities.controlled_load_label": "Controlled load this period (kWh, if any)",
    "tools.utilities.total_amount_label": "Total amount due ($)",
    "tools.utilities.household_size_label": "People in the household",
    "tools.utilities.compare_button": "Compare",
    "tools.utilities.result_title": "Your result",
    "tools.utilities.rank_line": "Your plan ranks {rank} of {total} for your usage.",
    "tools.utilities.cheapest_plan_line": "Cheapest available: {retailer} — {plan_name}, about ${amount}/yr.",
    "tools.utilities.you_are_cheapest": "You're already on the cheapest plan we found for your usage.",
    "tools.utilities.potential_saving": "Potential saving",
    "tools.utilities.your_bill_label": "Your bill, annualised",
    "tools.utilities.saving_per_year": "${amount}/yr",
    "tools.utilities.confirm_link": "Confirm on Energy Made Easy before switching →",
    "tools.utilities.tou_blended_note": "This plan's time-of-use rates are shown as one blended average — your real saving may vary by when you use power.",
    "tools.utilities.conditional_discount_note": "Shown at the unconditional (undiscounted) price — some plans offer a further discount on conditions like on-time payment or direct debit.",
    "tools.utilities.solar_note": "Solar feed-in credits aren't included in this comparison — they depend on your own export, not the plan you're compared against.",
    "tools.utilities.aer_unavailable": "Automatic plan comparison is temporarily unavailable — compare plans yourself at energymadeeasy.gov.au.",
    "tools.utilities.badge_switch": "⚠ Could save",
    "tools.utilities.badge_cheapest": "✓ CHEAPEST",
    "tools.utilities.badge_benchmark": "ℹ BENCHMARK",
    "tools.utilities.benchmark_water_title": "How your water use compares",
    "tools.utilities.benchmark_water_note": "Water is a monopoly service — there's no plan to switch to. This compares your usage to a typical household your size.",
    "tools.utilities.benchmark_us_title": "How your rate compares",
    "tools.utilities.benchmark_us_note": "Compared to the published state-average rate — not every US electricity/gas market allows switching retailer.",
    "tools.utilities.benchmark_manual_title": "How your bill compares",
    "tools.utilities.benchmark_manual_note": "Compared to a typical deal for this service — not a live market scan.",
    "tools.utilities.gap_more": "About ${amount}/yr more than typical.",
    "tools.utilities.gap_less": "About ${amount}/yr less than typical — nice.",
    "tools.utilities.state_comparator_link": "Check your state's official comparator →",
    "tools.utilities.projection_intro": "If you switched and invested the saving…",
    "tools.utilities.save_button": "Save this check",
    "tools.utilities.save_confirm": "Saved.",
    "tools.utilities.rescan_button": "Rescan this bill",
    "tools.utilities.dashboard_title": "Your utility bills",
    "tools.utilities.dashboard_card_total": "Household utilities",
    "tools.utilities.dashboard_card_saving": "Potential saving/yr",
    "tools.utilities.dashboard_card_cheapest": "Already on cheapest",
    "tools.utilities.dashboard_card_cheapest_value": "{cheapest} of {comparable}",
    "tools.utilities.dashboard_card_projection": "Combined saving invested 10y",
    "tools.utilities.dashboard_add_button": "＋ Scan another bill",
    "tools.utilities.dashboard_row_saving": "${amount}/yr",
    "tools.utilities.dashboard_row_was": "was ${amount} last yr",
    "tools.utilities.dashboard_empty": "No bills checked yet.",
    "tools.utilities.history_title": "History",
    "tools.utilities.back_to_dashboard": "← All bills",
    "tools.utilities.simplifications_title": "Simplifications used here",
    "tools.utilities.simplifications_body": (
        "Compared retailers are a curated list of major providers, not "
        "every retailer in the market. Time-of-use plans are shown as one "
        "blended average rate. Plan availability is shown as \"generally "
        "available\" and isn't checked against your exact address. US "
        "benchmark rates are published state averages, refreshed "
        "periodically rather than live. Nothing here is personal advice — "
        "always confirm on the retailer's or regulator's own site before "
        "switching."
    ),
    "tools.utilities.disclaimer": "Described calculations from public data — not advice to switch, and not personal financial advice.",
    "tools.utilities.admin_typical_deals_title": "Typical deal rates (admin)",
    "tools.utilities.admin_typical_deals_note": "Editable benchmark figures for manual-entry services (internet, mobile) shown to visitors as ℹ BENCHMARK.",

    # Part 22: the ONE shared "your bills" dashboard both Utilities and
    # Insurance render (see app.py's _render_bill_checks_dashboard) -
    # deliberately neutral wording (never "utility bills") since rows
    # from both tools sit in the same table and totals.
    "tools.bills_dashboard.title": "Your bills",
    "tools.bills_dashboard.card_total": "Total bills / year",
    "tools.bills_dashboard.card_saving": "Potential saving/yr",
    "tools.bills_dashboard.card_cheapest": "Already on cheapest",
    "tools.bills_dashboard.card_cheapest_value": "{cheapest} of {comparable}",
    "tools.bills_dashboard.card_projection": "Combined saving invested 10y",
    "tools.bills_dashboard.row_saving": "${amount}/yr",
    "tools.bills_dashboard.row_was": "was ${amount} last yr",
    "tools.bills_dashboard.empty": "No bills checked yet.",

    # Part 22: 🛡️ Insurance bill check (Tools tool #4) - a sibling of
    # ⚡ Utilities bill check, same text-dict shape, insurance-flavoured.
    "tools.insurance.title": "🛡️ Insurance bill check",
    "tools.insurance.subtitle": (
        "Scan or type in a renewal notice — health, car, home & contents, or CTP — and see if "
        "you're paying more than you need to, and what the saving could be worth invested."
    ),
    "tools.insurance.trial_note": "Your first check is free — shared with Utilities bill check (one free check across both tools).",
    "tools.insurance.checks_left_month": "{used} of {cap} checks left this month (shared with Utilities bill check).",
    # Owner bypass, 8 Sep 2026 - see tools.utilities.unlimited_owner above.
    "tools.insurance.unlimited_owner": "Unlimited checks on your account.",
    "tools.insurance.blocked_trial_used_paywall_off": "Your free check is used — paid plans open soon.",
    "tools.insurance.blocked_needs_subscription": "You've used your free check. An active subscription unlocks {cap} bill checks a month, shared across Utilities and Insurance.",
    "tools.insurance.blocked_monthly_cap": "You've used all {cap} checks this month across Utilities and Insurance — more open up next month.",
    "tools.insurance.subscribe_button": "Subscribe",
    "tools.insurance.input_mode_upload": "\U0001F4F7 Upload a photo/PDF",
    "tools.insurance.input_mode_manual": "✍️ Enter it manually",
    "tools.insurance.upload_label": "Drag and drop your renewal/policy notice (photo or PDF, first 3 pages)",
    "tools.insurance.upload_button": "Read this notice",
    "tools.insurance.upload_privacy_note": (
        "The image is read once in memory and never saved — no names, addresses, policy numbers, "
        "vehicle registration or health details are ever kept, only the numbers below."
    ),
    "tools.insurance.extracting_spinner": "Reading your notice…",
    "tools.insurance.extraction_failed": "Couldn't read this notice — try a clearer photo, or enter the fields below manually.",
    "tools.insurance.review_title": "What we read — check these",
    "tools.insurance.policy_type_label": "Policy type",
    "tools.insurance.policy_health": "🇦🇺 Health",
    "tools.insurance.policy_car": "\U0001F697 Car",
    "tools.insurance.policy_home": "\U0001F3E0 Home & contents",
    "tools.insurance.policy_ctp": "CTP (compulsory third party)",
    # 9 Sep 2026 fix - plain (no emoji/parenthetical) policy-type names for
    # use inline in the benchmark empty-state sentence below.
    "tools.insurance.policy_car_short": "Car",
    "tools.insurance.policy_home_short": "Home",
    "tools.insurance.policy_ctp_short": "CTP",
    "tools.insurance.state_label": "State",
    "tools.insurance.premium_amount_label": "Premium amount ($)",
    "tools.insurance.premium_period_label": "Billed per",
    "tools.insurance.period_year": "Year",
    "tools.insurance.period_month": "Month",
    "tools.insurance.period_fortnight": "Fortnight",
    "tools.insurance.period_week": "Week",
    "tools.insurance.excess_label": "Excess ($, if shown)",
    "tools.insurance.tier_label": "Tier",
    "tools.insurance.tier_gold": "Gold",
    "tools.insurance.tier_silver": "Silver",
    "tools.insurance.tier_bronze": "Bronze",
    "tools.insurance.tier_basic": "Basic",
    "tools.insurance.coverage_label": "Coverage",
    "tools.insurance.coverage_single": "Single",
    "tools.insurance.coverage_couple": "Couple",
    "tools.insurance.coverage_family": "Family",
    "tools.insurance.coverage_single_parent": "Single parent",
    "tools.insurance.cover_type_label": "Cover type",
    "tools.insurance.cover_type_comprehensive": "Comprehensive",
    "tools.insurance.cover_type_third_party": "Third party",
    "tools.insurance.vehicle_value_basis_label": "Vehicle value basis",
    "tools.insurance.vehicle_value_basis_agreed": "Agreed value",
    "tools.insurance.vehicle_value_basis_market": "Market value",
    "tools.insurance.sum_insured_building_label": "Sum insured — building ($)",
    "tools.insurance.sum_insured_contents_label": "Sum insured — contents ($)",
    "tools.insurance.compare_button": "Compare",
    "tools.insurance.save_button": "Save this check",
    "tools.insurance.save_confirm": "Saved.",
    "tools.insurance.disclaimer": (
        "Described calculations from public data — never advice to switch insurer, and never "
        "health or coverage advice."
    ),
    "tools.insurance.projection_intro": "If you switched (or closed the gap) and invested the saving…",
    "tools.insurance.rescan_button": "Rescan this policy",
    "tools.insurance.back_to_dashboard": "← All bills",
    "tools.insurance.history_title": "History",
    "tools.insurance.dashboard_add_button": "＋ Check another policy",
    # Health — the TRUE comparison.
    "tools.insurance.health_missing_fields": "We need your tier, coverage and state to compare — check those fields above.",
    "tools.insurance.health_unavailable": "Automatic policy comparison is temporarily unavailable — compare policies yourself at privatehealth.gov.au.",
    "tools.insurance.health_result_title": "Your result",
    "tools.insurance.rank_line": "Your policy ranks {rank} of {total} for the same tier, coverage and state.",
    "tools.insurance.you_are_cheapest": "You're already on the cheapest comparable policy we found.",
    "tools.insurance.cheapest_policy_line": "Cheapest comparable: {insurer} — {product_name}, about ${amount}/yr.",
    "tools.insurance.potential_saving": "Potential saving",
    "tools.insurance.your_premium_label": "Your premium, annualised",
    "tools.insurance.rebate_lhc_caveat": "Your own rebate tier and any Lifetime Health Cover loading aren't included here — they change your real out-of-pocket cost.",
    "tools.insurance.confirm_link": "Confirm on privatehealth.gov.au before switching →",
    # Car / home / CTP — BENCHMARK, never a fake comparison.
    "tools.insurance.benchmark_title": "How your premium compares",
    "tools.insurance.benchmark_note": "Car, home and CTP quotes are individualised — there's no public plan to rank against. This compares your premium to a typical premium for this policy type and state.",
    "tools.insurance.gap_more": "About ${amount}/yr more than typical.",
    "tools.insurance.gap_less": "About ${amount}/yr less than typical — nice.",
    # 9 Sep 2026 fix: replaces a bare "—" for the no-typical-premium-set
    # case (owner report) - admin gets a pointer to where to fix it,
    # visitors get an honest "not available yet" instead of a dead dash.
    "tools.insurance.benchmark_missing_admin": "No typical premium set for {policy_state} yet — add one under Typical premium rates below.",
    "tools.insurance.benchmark_missing_visitor": "No typical-premium benchmark available for this policy type yet.",
    "tools.insurance.creep_line": "Your premium rose {premium_pct}% since your last saved check.",
    "tools.insurance.creep_line_with_sum_insured": "Your premium rose {premium_pct}% — sums insured rose {sum_pct}%.",
    "tools.insurance.creep_unlock_hint": "Scan last year's notice too to see how much your premium has crept since renewal.",
    "tools.insurance.excess_vs_premium_note": "A higher excess usually means a lower premium, and vice versa — a factual trade-off, not a recommendation either way.",
    "tools.insurance.moneysmart_link": "Insurers price loyalty — requoting at renewal is free. See Moneysmart's insurance guides →",
    # Shared badges (resolved per-row by app.py's _bill_row_badge_label).
    "tools.insurance.badge_switch": "⚠ Cheaper comparable policy found",
    "tools.insurance.badge_cheapest": "✓ Looks competitive",
    "tools.insurance.badge_benchmark": "ℹ BENCHMARK",
    "tools.insurance.admin_typical_premiums_title": "Typical premium rates (admin)",
    "tools.insurance.admin_typical_premiums_note": "Editable benchmark figures per policy type and state, shown to visitors as ℹ BENCHMARK on car/home/CTP checks.",

    "home.hiw.kicker": "HOW IT WORKS",
    "home.hiw.h2_factual": "Search. Compute. Inspect.",
    "home.hiw.h2_signal": "Search. Score. Decide.",
    "home.hiw.step1_title": "Type any ticker",
    "home.hiw.step1_desc": (
        "ASX (CSL.AX) or US (AAPL). Live data is pulled on the spot &mdash; "
        "prices, cash flows, news, search trends, social chatter."
    ),
    "home.hiw.step2_title_factual": "Get one transparent calculation",
    "home.hiw.step2_desc_factual": (
        "The Value Score blends the quality calculation, MOS (the gap "
        "between price and intrinsic value), psychology and discovery "
        "&mdash; the same arithmetic every time, with every input shown."
    ),
    "home.hiw.step2_title_signal": "Get one honest score",
    "home.hiw.step2_desc_signal": (
        "The Long Score blends business quality, margin of safety, crowd "
        "psychology and market attention &mdash; the same value-investing "
        "maths every time, with every input shown."
    ),
    "home.hiw.step3_title_factual": "See value AND psychology",
    "home.hiw.step3_desc_factual": (
        "Two separate calculations, never blurred: what the model computes "
        "from the business's own cash flows, and what the crowd has been "
        "doing to the price &mdash; both stated as numbers, side by side."
    ),
    "home.hiw.step3_title_signal": "See value AND timing",
    "home.hiw.step3_desc_signal": (
        "Two separate verdicts, never blurred: is this a good business to "
        "<em>own</em>, and is right now a sane <em>entry</em>? A great "
        "company can still be a bad buy today."
    ),
    "home.hiw.honesty": (
        "<b>The red-flag rule:</b> whenever a number rests on a default or "
        "average because real data wasn't available, it's shown in red. An "
        "estimate is never dressed up as a fact &mdash; you always know "
        "which numbers are computed and which are assumed."
    ),

    "home.results_day.kicker": "RESULTS DAY",
    "home.results_day.h2": "Reported this week",
    "home.results_day.col_ticker": "Ticker",
    "home.results_day.col_reported": "Reported",
    "home.results_day.col_value_now": "Value Score now",
    "home.results_day.col_vs_before": "vs before",
    "home.results_day.caption": (
        "Tickers that reported results in the last 7 days, with a computed "
        "before/after re-analysis - open a ticker's Deep Dive page for the "
        "full comparison and what moved."
    ),

    "home.results_calendar.kicker": "RESULTS CALENDAR",
    "home.results_calendar.h2": "Reporting this week",
    "home.results_calendar.col_ticker": "Ticker",
    "home.results_calendar.col_date": "Date",
    "home.results_calendar.col_status": "Status",
    "home.results_calendar.status_reported": "&#10003; reported",
    "home.results_calendar.status_expected": "~ expected",
    "home.results_calendar.caption": (
        "Dates from the data provider; confirmed dates marked ✓, estimates "
        "marked ~. "
    ),
    "home.results_calendar.caption_mine": "Your own tickers - ",
    "home.results_calendar.caption_link": "[Full Results Calendar →](/results-calendar)",

    "home.compounder.kicker": "RATIONAL COMPOUNDER RESEARCH",
    "home.compounder.h2": "Covered in depth today",
    "home.compounder.secsub": (
        "New companies are added as the research completes &mdash; each one "
        "takes weeks, not minutes."
    ),
    "home.compounder.sections_label": "Research sections",
    "home.compounder.verdict_label": "Written verdict",
    "home.compounder.request_title": "Which stock should be researched next?",
    "home.compounder.request_cta": "Tell us via Feedback &rarr;",

    "home.blog.kicker": "FROM THE BLOG",
    "home.blog.h2": "Latest research notes",
    "home.blog.secsub": "The reasoning behind the numbers, written out in full &mdash; ",
    "home.blog.all_posts": "all posts &rarr;",
    "home.blog.min_read": "min read",

    "home.cta.title": "Everything is free.",
    "home.cta.desc": (
        "Sign in (top left) to build a watchlist across every ticker you "
        "check and get the weekly {digest_word} digest."
    ),
    "home.cta.digest_watchlist": "watchlist",
    "home.cta.digest_signal": "signal",

    "home.what_you_get.tag": "WHAT YOU GET",
    "home.what_you_get.intro": "Every search answers three questions:",
    "home.what_you_get.q1_factual": "What is the intrinsic value?",
    "home.what_you_get.a1_factual": "shown next to today's price with the MOS stated as a percentage",
    "home.what_you_get.q1_signal": "What is it worth?",
    "home.what_you_get.a1_signal": "plus margin of safety vs today's price",
    "home.what_you_get.dcf_lead": "A live DCF with a per-stock discount rate,",
    "home.what_you_get.q2": "Is it a good business?",
    "home.what_you_get.a2": "A 0&ndash;100 Quality Score from profitability and balance-sheet tests.",
    "home.what_you_get.q3_factual": "What is the crowd doing?",
    "home.what_you_get.a3_factual": (
        "Psychology and discovery readings - distance from recent highs, "
        "volume, search and news attention - stated as numbers."
    ),
    "home.what_you_get.q3_signal": "Is now a sane entry?",
    "home.what_you_get.a3_signal": (
        "Crowd psychology and a technical entry zone &mdash; kept separate "
        "from the ownership question."
    ),
    "home.featured.open_deep_dive": "Open the full {ticker} Deep Dive →",
    "home.featured.rule_au": "Today's feature: the highest Value Score in last night's Australian scans.",
    "home.featured.rule_us": "Today's feature: the highest Value Score in last night's US scans.",

    "home.mood.market_mood": "{country} MARKET MOOD",
    "home.mood.live_reading": "live news-tone reading",
    "home.mood.hopeful": "Hopeful",
    "home.mood.neutral": "Neutral",
    "home.mood.anxious": "Anxious",
    "home.mood.today": "today",

    "chips.try_one": "Try one:",
    "chips.did_you_mean": "Did you mean:",

    "nl.title": "\U0001F50E Describe what you're looking for",
    "nl.caption": (
        "Plain English, e.g. “cheap ASX tech stocks” or “US "
        "small caps in healthcare” - translated into the Scanner's own "
        "country/universe/sector filters, which are always shown before "
        "results run so you can see (and change) exactly what was applied."
    ),
    "nl.signin_prompt": "Sign in (top left) to try natural-language screening.",
    "nl.input_aria": "Describe a screen",
    "nl.input_placeholder": "e.g. cheap quality compounders in Australian mining",
    "nl.button": "Screen",
    "nl.warn_empty": "Type what you're looking for first.",
    "nl.reading": "Reading your request...",

    "dd.data_as_of": "Data as of {date} (latest available daily close).",

    # Part 34.6 (11 Sep 2026, superseded by Part 37's two-band picker -
    # see _SCANNER_PICKER_BANDS, app.py): the picker above reaches all 30
    # universes on its own, so this expander's old "+{n} more universes"
    # framing (n was
    # always 0 the moment the new picker covers everything) no longer
    # makes sense - reworded to describe what this expander is actually
    # still for: toggling AU/USA broadly and the Sector filter, neither
    # of which the pill picker itself exposes. The country checkboxes +
    # universe selectbox mechanism inside it is otherwise UNCHANGED (Part
    # 34's own instruction: "the existing country/universe selectbox
    # further down stays as-is").
    "scanner.change_expander": "Browse by country & filter by sector",
    "scanner.change_instruction": (
        "Tick one or more countries, then pick a single universe to scan - "
        "each universe below is scanned entirely on its own (ASX 200 and "
        "ASX 300 are never blended together, and neither are any of the "
        "USA universes)."
    ),
    "scanner.country_au": "Australia",
    "scanner.country_us": "USA",
    # Stage 1b (3 Oct 2026, Director-directed): FTSE/TSX universes are
    # PRIVATE by default - the Scanner's own country picker already
    # skips a private universe's country entirely (see scan_store.
    # is_private_universe()), so these labels aren't reachable there
    # yet either, but added here for the same future-proofing reason.
    "scanner.country_uk": "United Kingdom",
    "scanner.country_ca": "Canada",
    # Stage 1 Japan, Commit B (3 Oct 2026, Director-directed) - same
    # future-proofing status as the UK/CA labels just above.
    "scanner.country_jp": "Japan",
    "scanner.universe_label": "Universe",
    "scanner.pick_country_info": "Tick at least one country above to pick a universe to scan.",
    "scanner.run_scan_button": "Run Scan",
    "scanner.resolving_spinner": "Resolving universe...",
    "scanner.no_stocks_warning": "No stocks matched this universe/sector - try a different selection.",
    "scanner.empty_message": "Pick a country, universe, and (optionally) a sector above, then click Run Scan.",
    "scanner.pills_label": "Popular universes",
    "scanner.sort_by_label": "Sort by",
    "scanner.sort_mos": "MOS",
    "scanner.sort_quality": "Quality",
    "scanner.sort_moat": "Moat",
    "scanner.sort_price": "Price",
    "scanner.rank_col": "#",
    "scanner.scan_of": "scan of {when}",
    # Part 34 addendum 34.7 (11 Sep 2026): two-part date line for a
    # universe the nightly reprice pass has refreshed since its last full
    # fundamentals scan - see scan_store.load_scan()'s own docstring.
    "scanner.scan_of_repriced": "fundamentals scan of {scan_when} · prices updated {price_when}",
    # 34.8 (Part 34 addendum, 11 Sep 2026): row-cap guard note, shown only
    # when a universe's overnight table has more rows than the render cap.
    "scanner.row_cap_note": "showing the top {cap} of {total} by value score - use the filters to narrow",
    # Part 37 (12 Sep 2026): replaces Part 34.6's four row labels + "+N
    # more" pair with two band labels (Option B of universe_picker_fix_
    # options_mock.html - owner-picked, everything visible, no "more").
    # Flags are SVG in the picker's own HTML (see _FLAG_AU_SVG/_FLAG_US_SVG,
    # app.py) - deliberately NOT baked into this string as emoji, since
    # emoji flags are the exact bug being fixed (bare "au"/"us" letters on
    # Windows).
    "scanner.picker_band_australia": "AUSTRALIA",
    "scanner.picker_band_usa": "USA",
    # PART 4 STEP 4.2 (Director, 8 Oct 2026, instruction_health_fixes_
    # chart_and_new_markets.md): owner-only while every universe in
    # each of these bands stays private.
    "scanner.picker_band_uk": "UNITED KINGDOM",
    "scanner.picker_band_canada": "CANADA",
    "scanner.picker_band_japan": "JAPAN",
    "scanner.picker_band_europe": "EUROPE",
    "scanner.picker_private_marker": "private",
    # TASK 1 fix (Director, 9 Oct 2026, instruction_scanner_chips_
    # trusts_japan_sectors.md): a non-owner's ?universe= deep link to a
    # currently-private market is refused with this plain-English
    # reason, never a silent fallback to whatever universe's data
    # happens to render below it.
    "scanner.universe_refused": "{universe} is not public yet.",
    # PART 4 STEP 4.3: the task's own exact wording - "a column that
    # does not exist for a market shows 'not available for this
    # market'."
    "scanner.not_available_for_market": "not available for this market",
    # Proposal 5 of the Director's numbered fix-proposal round (8 Oct
    # 2026): a visitor sees a PLAIN-WORDS reason, never the technical
    # one stored for the owner. "price_unit" is the one recognised
    # technical reason in production today (fundamentals_data._check_
    # price_unit_guard()'s own stored string); "generic" is the catch-
    # all for any future reason text this map hasn't learned yet - a
    # visitor must never see raw internal wording verbatim, even for a
    # reason type nobody has mapped here.
    "scanner.na_reason_price_unit": "price units could not be confirmed",
    "scanner.na_reason_generic": "this figure could not be confirmed",
    # Part 34.6 (11 Sep 2026): sector-word pill labels, translated (index/
    # universe PROPER names like "S&P 500"/"Dow Jones 30"/"Dividend
    # Aristocrats" stay in English everywhere on this site, matching the
    # existing universe selectbox's own long-standing convention - only
    # these generic sector words need a Spanish string).
    "scanner.sector_pill_financials": "Financials",
    "scanner.sector_pill_materials_mining": "Materials & Mining",
    "scanner.sector_pill_health_care": "Health Care",
    "scanner.sector_pill_consumer": "Consumer",
    "scanner.sector_pill_industrials": "Industrials",
    "scanner.sector_pill_areits": "A-REITs",
    "scanner.sector_pill_all_technology": "All Technology",
    "scanner.sector_pill_technology": "Technology",
    "scanner.sector_pill_healthcare": "Healthcare",
    "scanner.sector_pill_energy": "Energy",

    # Part 38.1 (12 Sep 2026): the collapsed-by-default sector toggle chip
    # (scanner_full_page_mock.html) - the arrow flips direction and the
    # chip goes teal once a band's sector pills are showing.
    "scanner.sector_toggle_collapsed": "🏷 Filter by sector ▾",
    "scanner.sector_toggle_expanded": "🏷 Sectors ▴",

    # Part 38.3: market-pulse tile labels/details - every value falls
    # back to "-" when the field is missing across the whole universe
    # (see _render_scanner_pulse_tiles), so these strings never need to
    # describe a missing value themselves.
    "scanner.pulse_scanned_label": "Scanned tonight",
    "scanner.pulse_scanned_detail": "of the {universe}",
    "scanner.pulse_undervalued_label": "Rated UNDERVALUED",
    "scanner.pulse_undervalued_detail": "{pct}% of the universe",
    "scanner.pulse_mos_label": "Median margin of safety",
    "scanner.pulse_mos_detail": "price vs intrinsic value",
    "scanner.pulse_quality_label": "Quality ≥ 80 going cheap",
    "scanner.pulse_quality_detail": "high quality + MOS > 30%",

    # Part 38.4: score histogram panel.
    "scanner.hist_heading": "Where tonight's value scores landed",
    "scanner.hist_caption": (
        "Each bar is a score band - the green tail on the right is where "
        "the scanner's attention goes."
    ),
    "scanner.hist_desc": (
        "Bar chart of {n} stocks' value scores, grouped into {buckets} "
        "score bands - taller, greener bars toward the right are where "
        "the scanner's attention goes."
    ),
    # Shared "not enough data to plot" fallback for both new chart panels.
    "scanner.chart_no_data": "Not enough stocks with the needed data to chart yet.",

    # Part 38.5: the Value Map panel.
    "scanner.vmap_heading": "The Value Map - every stock, one dot",
    "scanner.vmap_caption": (
        "Cheapness across, quality up. The green corner is where cheap "
        "meets high quality - hover any dot to name it, click to open its "
        "page."
    ),
    "scanner.vmap_corner_label": "CHEAP & HIGH QUALITY",
    "scanner.vmap_cap_note": "top {cap} of {total} shown - the full list is in the table below",
    "scanner.vmap_clip_note": (
        "{n} stock(s) beyond the chart's right edge are pinned there "
        "(an extreme MOS value would otherwise squash every other dot)"
    ),
    "scanner.vmap_xaxis": "Margin of safety (cheapness) →",
    "scanner.vmap_yaxis": "Quality ↑",
    "scanner.vmap_hover_price": "Price",
    "scanner.vmap_hover_mos": "MOS",
    "scanner.vmap_hover_quality": "Quality",
    "scanner.vmap_hover_score": "Value Score",
    "scanner.vmap_desc": (
        "Scatter of {n} stocks, margin of safety across and quality up - "
        "top standouts in the cheap-and-high-quality corner: {standouts}."
    ),

    "comparison.empty_message": "Search two or more tickers above to run a Comparison.",
    # Part 6 (Comparison opener): the new [ticker] VS [ticker] input row +
    # popular-pair chips, and the head-to-head table shown for paying
    # visitors above the existing full comparison table.
    # Commit 2 (27 Sep 2026): replaced the fixed "+ add third" (stopped
    # at 3 tickers) with an open-ended "+ add company" that keeps adding
    # slots up to compare_config.COMPARE_MAX_TICKERS.
    "comparison.add_company": "+ Add company",
    "comparison.compare_button": "Compare",
    "comparison.need_two_warning": "Enter at least two tickers to compare.",
    # {cap}/{entered}: the max-tickers cap and how many were actually
    # typed/shared - same cap, same message, for every entry point that
    # can start a comparison (search bar, "+ add company", a shared URL)
    # since they all route through _dispatch_search()'s one check.
    "comparison.max_tickers_warning": (
        "You can compare up to {cap} companies at a time - showing the "
        "first {cap} of the {entered} you entered."
    ),
    "comparison.popular_pairs_label": "Popular comparisons",
    "comparison.h2h_heading": "Head-to-head",
    "comparison.h2h_metric_col": "Metric",
    "comparison.h2h_price_model": "Price &rarr; Model estimate",
    "comparison.h2h_quality_moat": "Quality / Moat",
    "comparison.h2h_roic_wacc": "ROIC vs WACC",
    "comparison.h2h_caption": (
        "A described comparison of stated calculations, not a "
        "recommendation - the greener figure on each line is simply the "
        "higher number, nothing more."
    ),
    # TASK 62 (Director-directed, 15 Nov 2026): the Comparison page's
    # score row/column now always shows the steady "Top 200" figure
    # (excludes today's live news/attention), never Long Score/Value
    # Score's own live-attention number - this label and caption say so.
    "comparison.h2h_score_top200": "Value Score (Top 200)",
    "comparison.h2h_top200_caption": (
        "Same score the Top 200 ranks on - excludes today's live "
        "news/attention."
    ),

    # Compare Commit 3 (27 Sep 2026, owner-directed): named saved
    # comparison lists, signed-in only - see compare_lists_store.py.
    "comparison.save_button": "\U0001F4BE Save this comparison",
    "comparison.save_signin_prompt": "Sign in to save this comparison.",
    "comparison.save_signin_cta": "Sign in",
    "comparison.save_caption": "Save these {count} companies as a named list.",
    "comparison.save_name_label": "List name",
    "comparison.save_name_placeholder": "e.g. My retail picks",
    "comparison.save_confirm": "Save",
    "comparison.save_success": "Saved “{name}”.",
    "comparison.error_name_required": "Enter a name for this list.",
    "comparison.error_name_too_long": "Use a shorter name (60 characters or fewer).",
    "comparison.error_no_tickers": "Nothing to save yet.",
    "comparison.error_not_signed_in": "Sign in to save this comparison.",
    "comparison.error_name_taken": "You already have a list with that name.",
    "comparison.saved_lists_heading": "My saved lists",
    "comparison.no_saved_lists": "No saved lists yet.",
    "comparison.list_ticker_count": "{count} companies",
    "comparison.load_button": "Load",
    "comparison.rename_button": "Rename",
    "comparison.delete_button": "Delete",
    "comparison.rename_name_label": "New name",
    "comparison.rename_confirm": "Save name",
    "comparison.rename_cancel": "Cancel",
    "comparison.delete_confirm_question": "Delete “{name}”? This can't be undone.",
    "comparison.delete_confirm_yes": "Yes, delete",
    "comparison.delete_confirm_cancel": "Cancel",

    # TASK 55 (13 Nov 2026) - compact chip entry, editable saved
    # lists, private notes (COMPARE_CHIP_ENTRY_LIVE).
    "comparison.chip_add_placeholder": "Add a ticker (e.g. AAPL) - paste several at once",
    "comparison.chip_add_button": "Add",
    "comparison.chip_remove_label": "{ticker} ✕",
    "comparison.saved_list_label": "Saved list",
    # TASK 58 (14 Nov 2026) repurposed this value to double as the
    # "start fresh" option in the saved-list selector (see
    # app._render_comparison_saved_list_selector()'s own docstring) -
    # the i18n KEY is unchanged (every call site keys off the name
    # "comparison.no_list_selected", including the TASK 55 test file's
    # own sentinel check), only the displayed text changed.
    "comparison.no_list_selected": "+ Start a new list",
    "comparison.update_list_button": "Update “{name}”",
    "comparison.more_actions_button": "More",
    "comparison.save_as_new_button": "Save as new list",
    "comparison.notes_column_header": "My notes",
    "comparison.notes_caption": "Private notes - visible only to you. Click a cell to type; saves automatically.",
    "comparison.error_note_too_long": "Keep notes to 280 characters or fewer.",

    # TASK 58 (14 Nov 2026) - Companies multiselect entry, "+ Start a
    # new list", one-row Compare/Save (still COMPARE_CHIP_ENTRY_LIVE).
    "comparison.companies_label": "Companies",
    "comparison.companies_placeholder": "Type a ticker or company name",
    "comparison.companies_caption": "{count} companies · type a ticker or company name, press Enter",
    "comparison.clear_all_link": "Clear all",
    "comparison.save_new_list_button": "Save as new list…",

    # Mega-batch Part 7: Results Calendar week board.
    "calendar.subtitle": "Every report this week, at a glance.",
    "calendar.methodology": (
        "Dates from the data provider; confirmed dates marked ✓, "
        "estimates marked ~. Descriptions of calculations, not "
        "recommendations."
    ),
    "calendar.filter_all": "All",
    "calendar.filter_my_tickers": "My tickers",
    "calendar.filter_universe": "Universe...",
    "calendar.filter_sign_in": "Sign in (top left) to filter to your own tickers.",
    "calendar.filter_empty_my_tickers": "Nothing saved to your watchlist, portfolio, or alerts yet.",
    "calendar.week_this": "This week",
    "calendar.week_next": "Next week",
    "calendar.today_badge": "Today",
    "calendar.status_reported": "✓ reported",
    "calendar.status_expected": "~ expected",
    "calendar.pending_reanalysis": "re-analysis pending",
    "calendar.pending_before_after": "before/after coming",
    "calendar.later_heading": "Later this month",
    "calendar.empty_week": "Nothing reported or expected this week.",
    "calendar.empty_next_week": "Nothing expected next week yet.",
    "calendar.empty_later": "Nothing further expected this month yet.",
    "calendar.deep_dive_link": "Deep Dive →",
    "calendar.weekend_note": "Also reporting this weekend:",

    "portfolio.title": "My Portfolio",
    "portfolio.signin_prompt": (
        "Sign in (top left) to track your long-term holdings here. This is "
        "private to your account - nobody else, including other signed-in "
        "visitors, can see it."
    ),
    "portfolio.scoring_spinner": "Scoring your holdings...",

    # Part 44 (13 Sep 2026, mock: portfolio_landing_options_mock.html):
    # pulse header band (Option A), switcher cards (Option B), loading
    # skeleton + first-visit state (Option C).
    "portfolio.pulse.scope_all": "All portfolios",
    "portfolio.pulse.holdings_count": "{n} holding(s)",
    "portfolio.pulse.tile_value": "Total value",
    "portfolio.pulse.tile_today": "Today",
    "portfolio.pulse.tile_return": "Total return",
    "portfolio.pulse.tile_income": "Income this FY",
    "portfolio.pulse.tile_health": "Portfolio health",
    "portfolio.pulse.since_buy": "since buy",
    "portfolio.pulse.weighted_avg": "weighted avg · 0-100",
    "portfolio.pulse.div_franking": "div. received + franking",
    "portfolio.pulse.footnote_price": "{n} holding(s) without a live price excluded.",
    "portfolio.pulse.footnote_buy": "{n} holding(s) without a buy price excluded.",
    "portfolio.pulse.caption": (
        "Every figure above is one this page already computes from your holdings - "
        "described calculations, not advice. Nothing new is fetched for this band."
    ),
    # PART 1 STEP 1.5 (Director, 8 Oct 2026, instruction_health_fixes_
    # chart_and_new_markets.md): "if the stored kind is STOCK and the
    # data provider's quote type says fund, show one small line under
    # the table naming those tickers." Never changes a holding's own
    # stored kind - display only.
    "portfolio.holdings.stock_as_fund_notice": (
        "Stored as a stock; the data provider reports a fund. Edit the holding to "
        "change its type. ({tickers})"
    ),
    "portfolio.switcher.all": "\U0001F4E6 All portfolios",
    "portfolio.switcher.new_manage": "＋ New / manage",
    "portfolio.switcher.count_only": "{n} holding(s)",
    "portfolio.switcher.value_and_count": "{value} · {n} holding(s)",
    "portfolio.firstvisit.headline": "Track what you own the way this site scores everything else",
    "portfolio.firstvisit.step1_h": "Add your first holding",
    "portfolio.firstvisit.step1_p": (
        "Ticker, shares, buy price - or import your broker's CSV in one click."
    ),
    "portfolio.firstvisit.step2_h": "Get every score, live",
    "portfolio.firstvisit.step2_p": (
        "Health, income with franking, progress since purchase - computed nightly "
        "for what you actually hold."
    ),
    "portfolio.firstvisit.step3_h": "Stress-test it",
    "portfolio.firstvisit.step3_p": (
        "Crisis replays, Monte Carlo, the rebalance sandbox and The Toll - on your "
        "real portfolio, without touching it."
    ),
    "portfolio.firstvisit.cta_add": "＋ Add first holding",
    "portfolio.firstvisit.cta_import": "Import broker CSV",
    "portfolio.firstvisit.caption": (
        "Described calculations from what you enter, computed the same way for "
        "everyone - never advice on what to buy or sell."
    ),

    "portfolio.tab_holdings": "\U0001F4BC Holdings",
    "portfolio.tab_income": "\U0001F4B0 Income",
    "portfolio.tab_tax": "\U0001F9FE Tax",
    "portfolio.tab_overview": "\U0001F4CA Overview & P/L",
    "portfolio.tab_health": "\U0001FA7A Health & News",
    "portfolio.tab_progress": "\U0001F4C8 Progress",
    "portfolio.tab_etfs": "\U0001F9FA My ETFs",
    "portfolio.tab_stress": "\U0001F9EA Stress Test",
    "portfolio.tab_ask": "\U0001F4AC Ask",
    "portfolio.tab_alerts": "\U0001F514 My alerts",

    # Part 40 (13 Sep 2026, mock: section 2 of services_2345_mock.html) -
    # Tax & CGT ledger.
    "portfolio.tax.caption": (
        "Per-holding CGT figures from your own inputs, at the marginal tax rate "
        "you set below. Described calculations from your inputs - not tax advice; "
        "confirm with your accountant."
    ),
    "portfolio.tax.rate_label": "Your marginal tax rate (%)",
    "portfolio.tax.rate_save": "Save",
    "portfolio.tax.rate_saved_toast": "Saved.",
    "portfolio.tax.rate_combined_note": (
        "This combined view uses a temporary rate for this session only - switch "
        "to a single portfolio above to save your tax rate."
    ),
    "portfolio.tax.no_rate": "Enter your marginal tax rate above to see estimated tax figures.",
    "portfolio.tax.tile_realised": "Realised gains, this FY",
    "portfolio.tax.tile_realised_empty": "No sales recorded this FY",
    "portfolio.tax.tile_unrealised": "Unrealised gains (total)",
    "portfolio.tax.tile_est_cgt": "Est. CGT if sold everything today",
    "portfolio.tax.tile_est_cgt_sub": "at your {rate:.0f}% marginal rate, losses netted against gains",
    "portfolio.tax.tile_est_cgt_no_rate": "set your rate above",
    "portfolio.tax.col_holding": "Holding",
    "portfolio.tax.col_held_since": "Held since",
    "portfolio.tax.col_cost_base": "Cost base",
    "portfolio.tax.col_value": "Value",
    "portfolio.tax.col_gain": "Unrealised gain",
    "portfolio.tax.col_discount": "Discount status",
    "portfolio.tax.col_est_tax": "Est. tax if sold",
    # Part 46.2 (13 Sep 2026, owner-reported: the Discount status column
    # showed a bare "-" for a holding currently at a loss, with no context
    # on why there's no eligibility countdown). Loss rows never face the
    # discount question at all (see the table-build comment in app.py),
    # so this replaces the bare dash with a labelled one.
    "portfolio.tax.status_loss": "— (currently a loss)",
    "portfolio.tax.status_au_eligible": "✓ eligible",
    "portfolio.tax.status_au_pending": "⏳ in {n} days ({date})",
    "portfolio.tax.status_us_eligible": "long-term",
    "portfolio.tax.status_us_pending": "long-term in {n} days",
    "portfolio.tax.est_tax_both": "{now} now → {later} if you wait",
    "portfolio.tax.est_tax_offset": "offsets {amount}",
    "portfolio.tax.csv_button": "⬇ Year-end summary for your accountant (CSV)",
    "portfolio.tax.fy_rule": (
        "Realised gains follow each holding's own listing convention: AU "
        "holdings (AUD) use the AU financial year (1 Jul-30 Jun); every other "
        "holding uses the US calendar year (1 Jan-31 Dec)."
    ),
    "portfolio.tax.us_note": (
        "The 50% CGT discount modelled above is the AU 12-month rule. US holdings "
        "show a long-term/short-term status for your own reference, but no discount "
        "is applied here - confirm the US long-term capital-gains rate that applies "
        "to you with your accountant."
    ),
    "portfolio.tax.empty": "No holdings with a cost base yet.",

    "portfolio.income_fwd.heading": "Next 12 months",
    "portfolio.income_fwd.empty": "No recent payment history to project forward from yet.",
    "portfolio.income_fwd.tile_expected": "Expected income",
    "portfolio.income_fwd.tile_expected_sub": "Grossed up with franking credits: {grossed}",
    "portfolio.income_fwd.tile_yield": "Forward yield",
    "portfolio.income_fwd.tile_yield_sub": "Grossed-up forward yield: {grossed}",
    "portfolio.income_fwd.tile_next": "Next payment",
    "portfolio.income_fwd.tile_next_sub": "{amount} expected around {month}",
    "portfolio.income_fwd.chart_caption": (
        "Estimate only - assumes each holding repeats its last 12 months of payments "
        "at the same amount and month next year. Not a promise of future income."
    ),
    "portfolio.income_fwd.goal_heading": "Income goal",
    "portfolio.income_fwd.goal_input": "Annual income goal (AUD)",
    "portfolio.income_fwd.goal_combined_note": (
        "Switch to a single portfolio to set and save an income goal - this figure "
        "isn't saved in the combined view."
    ),
    "portfolio.income_fwd.goal_progress": (
        "{pct:.0f}% of your goal at today's grossed-up forward yield ({yield_pct:.1f}%). "
        "About {gap} more invested at this yield would close the gap."
    ),
    "portfolio.income_fwd.goal_no_yield": (
        "Set a goal once this portfolio has a projectable yield to track progress against it."
    ),

    "portfolio.etfs.empty": "No ETFs in this portfolio.",
    "portfolio.etfs.summary_title": "ETF sleeve summary",
    "portfolio.etfs.col_ticker": "Ticker",
    "portfolio.etfs.col_allocation": "Allocation",
    "portfolio.etfs.col_value": "Value",
    "portfolio.etfs.col_mer": "MER",
    "portfolio.etfs.col_fee_cost": "Fee p.a. (A$)",
    "portfolio.etfs.mer_na": "n/a",
    "portfolio.etfs.mer_na_tooltip": "fee not available",
    "portfolio.etfs.mer_source_note": "source: {source}, as of {date}",
    "portfolio.etfs.totals_fee_cost_label": "Total fee",
    "portfolio.etfs.col_return": "Return p.a.",
    "portfolio.etfs.col_yield": "Yield (TTM)",
    "portfolio.etfs.col_corr_sp500": "Corr. vs S&P 500",
    "portfolio.etfs.col_corr_asx200": "Corr. vs ASX 200",
    "portfolio.etfs.col_top_exposure": "Top exposure",
    "portfolio.etfs.totals_label": "Sleeve total",
    "portfolio.etfs.blended_label": "Blended",
    "portfolio.etfs.caption_return": (
        "* Historical total return from price + distributions, net of the "
        "fund's internal fee - a described calculation from past data, "
        "not a projection."
    ),
    "portfolio.etfs.cards_title": "Fund details",
    "portfolio.etfs.sector_chart_title": "Sector weights",
    "portfolio.etfs.top10_title": "Top 10 holdings",
    "portfolio.etfs.full_list_link": "Full list at issuer →",
    "portfolio.etfs.issuer_link_label": "Issuer page ↗",
    "portfolio.etfs.deep_dive_label": "Deep Dive ↗",
    "portfolio.etfs.category_label": "Category",
    "portfolio.etfs.no_sector_data": "Sector weightings unavailable for this fund.",
    "portfolio.etfs.no_top_holdings": "Top holdings unavailable for this fund.",
    "portfolio.etfs.overlap_title": "Overlap with your direct holdings",
    "portfolio.etfs.overlap_match": (
        # Note: "A$" is written "A\\$" (backslash-escaped) rather than
        # plain "A$" - three literal "$" in one st.markdown() string
        # otherwise gets parsed as two paired LaTeX math delimiters by
        # Streamlit's markdown-it + remark-math pipeline (the same bug
        # documented at this file's _escape_for_markdown() call site in
        # app.py - unsafe_allow_html does NOT suppress it, only a
        # backslash escape does).
        "⚠ {underlying} - held directly (A\\${direct}) and via {etf} "
        "({weight}% weight, ≈A\\${indirect}) - combined ≈A\\${combined}"
    ),
    "portfolio.etfs.overlap_none": (
        "No overlap found between your direct holdings and your ETFs' "
        "published top-10s."
    ),
    "portfolio.etfs.top5_title": "Top 5 combined exposures",
    # Fix round 10 #4: compute_overlap's "top5" list is padded with
    # direct-only holdings when there's little/no real ETF overlap, so a
    # fixed "Top 5" title could show as few as 1-4 rows, or even list
    # holdings with zero ETF overlap at all under a "Top 5" heading. The
    # block is hidden entirely when there's no overlap at all
    # (_overlap["matches"] empty); when there IS overlap but fewer than
    # 5 combined-exposure rows, this templated title is used instead so
    # the number in the heading always matches the row count shown.
    "portfolio.etfs.topn_title": "Top {n} combined exposures",
    "portfolio.etfs.overlap_caption": (
        "Computed from each fund's published top-10 - approximate; a "
        "described calculation, not a recommendation."
    ),
    "portfolio.etfs.whatif_title": "What-if projector",
    "portfolio.etfs.whatif_horizon_label": "Years",
    "portfolio.etfs.whatif_rate_label": "Assumed annual return %",
    "portfolio.etfs.whatif_result": (
        # Same "\\$" escaping as overlap_match above - two literal "$"
        # in one markdown string otherwise renders as LaTeX math.
        "At {rate}% p.a. for {years} years, your current A\\${value} ETF "
        "sleeve would become approximately A\\${result}."
    ),
    "portfolio.etfs.whatif_no_rate": (
        "Not enough historical return data to suggest a starting rate - "
        "set one yourself."
    ),
    "portfolio.etfs.whatif_caption": "A what-if calculation at the rate you set - not a forecast.",
    "portfolio.etfs.na": "—",

    "portfolio.stress.empty": "Add a holding with a live price to run a stress test.",
    "portfolio.stress.loading_spinner": "Replaying your holdings against historical prices...",
    "portfolio.stress.intro_caption": (
        "Your current holdings and weights applied to real historical prices "
        "+ distributions - facts about the past, not predictions about the "
        "future."
    ),
    "portfolio.stress.max_downside_title": "MAX DOWNSIDE",
    "portfolio.stress.max_upside_title": "MAX UPSIDE",
    "portfolio.stress.downside_line": (
        "{pct}% (A\\${value}) · {peak} to {trough} · {months} months to recover"
    ),
    "portfolio.stress.downside_line_no_recovery": (
        "{pct}% (A\\${value}) · {peak} to {trough} · not yet recovered"
    ),
    "portfolio.stress.upside_line": "{pct}% (A\\${value}) · {start} to {end}",
    "portfolio.stress.no_data": "Not enough shared price history across your holdings to replay this yet.",
    "portfolio.stress.drawdown_chart_title": "Drawdown history",
    "portfolio.stress.drawdown_chart_caption": "Worst fall from a peak: {pct}%",
    "portfolio.stress.upside_chart_title": "Upside history",
    "portfolio.stress.upside_chart_caption": "Best 12 months: +{pct}%",
    "portfolio.stress.runup_chart_title": "Run-up since start",
    "portfolio.stress.runup_chart_caption": "Growth since start: +{pct}%",
    "portfolio.stress.replayed_return_line": "Replayed {years}y return: {pct}% p.a.",
    "portfolio.stress.crisis_table_title": "Crisis replays",
    "portfolio.stress.rally_table_title": "Rally replays",
    "portfolio.stress.col_window": "Window",
    "portfolio.stress.col_shock": "Shock",
    "portfolio.stress.col_move_pct": "Portfolio move",
    "portfolio.stress.col_move_value": "Portfolio move (AUD)",
    "portfolio.stress.col_best_defender": "Best defender",
    "portfolio.stress.col_worst_hit": "Worst hit",
    "portfolio.stress.col_biggest_engine": "Biggest engine",
    "portfolio.stress.col_drag": "Biggest drag",
    "portfolio.stress.estimated_flag": "◆ estimated (proxied via sector/index × beta)",
    "portfolio.stress.data_fault_note": (
        "⚠ {tickers}: a split-adjustment data fault was detected in this "
        "ticker's price history - it's excluded from every number on this "
        "tab so it can't skew the portfolio figures."
    ),
    "portfolio.stress.data_fault_cell": "⚠ data fault — excluded",
    # Fix round 10 #3 ("guard on the guard"): once excluded holdings make
    # up too much of the portfolio's value, the portfolio-wide headline
    # numbers (max downside/upside, drawdown+run-up charts, replayed
    # return) stop being computed from a representative sample of the
    # portfolio and start being an artifact of whichever holdings
    # happened to survive - so those numbers are hidden rather than shown
    # looking authoritative. Per-holding rows, crisis/rally replay tables
    # and the shock grid are unaffected (they already mark faulty
    # holdings individually and stay informative on their own).
    "portfolio.stress.data_fault_headline_suppressed": (
        "⚠ Portfolio-wide numbers hidden: {tickers} have a data fault and "
        "together make up {pct}% of this portfolio's value - too much to "
        "exclude and still show a trustworthy portfolio-wide drawdown, "
        "best-12-months or replayed-return figure. Per-holding rows below "
        "still show what's available."
    ),
    # Corporate-actions follow-up (2026-09-07): admin-only expander next to
    # data_fault_note above, showing exactly what tripped the guard (date +
    # move size) rather than leaving it a silent badge - see app.py's
    # _stress_apply_guard / stress_engine.sanity_checked_history's new
    # diagnostic return.
    "portfolio.stress.data_fault_admin_diagnostics_title": "Admin: what tripped the guard",
    "portfolio.stress.data_fault_admin_diagnostic_row": (
        "{ticker}: {move_pct}% on {date} (threshold ±{threshold_pct}%)"
    ),
    "portfolio.stress.shock_grid_title": "Shock grid",
    "portfolio.stress.shock_grid_beta_line": "Portfolio beta (vs a blended S&P 500 / ASX 200 index): {beta}",
    "portfolio.stress.shock_grid_caption": (
        "A plain beta-weighted model, not a replay - a low-beta portfolio "
        "cushions crashes and damps rallies by the same mechanism."
    ),
    "portfolio.stress.rebalance_title": "⚖️ Rebalance sandbox",
    # Copy updated 12 Sep 2026, then reworded again same day when the
    # one-click presets/slider were replaced with two purely
    # informational reference tiles (see rebalance_optimizer_caption
    # below) after discussion of the presets' built-in bias toward
    # volatility over sustained quality - back to making clear this site
    # never fills in a suggested mix for you.
    "portfolio.stress.rebalance_never_suggests": (
        "This site never suggests weights - the figures below are "
        "historical-replay backtests on this mix's own past prices, not "
        "investment advice. Set your own what-if weights any time."
    ),
    "portfolio.stress.rebalance_never_modifies": (
        "Nothing here changes your real portfolio - this is a what-if "
        "calculation only."
    ),
    "portfolio.stress.rebalance_optimizer_caption": "What this mix has been capable of, historically:",
    # Part 30 (30.6, 11 Sep 2026 audit): reworded from "best 12-month
    # run" to "best replayed return (full period)" - this tile's search
    # objective changed from the single luckiest rolling 12 months to
    # the best FULL-PERIOD annualised return (see
    # _optimize_rebalance_weights' own Part 30 docstring note). The
    # comparison table's "Max upside (best 12 months)" row is unrelated
    # and unchanged.
    "portfolio.stress.bounds_up_label": "Best replayed return (full period, p.a.)",
    "portfolio.stress.bounds_up_note": (
        "the mix with the best annualised return over the whole 15y "
        "replay - no longer the single luckiest 12 months"
    ),
    # Unbadged in the owner-approved mock (rebalance_sandbox_upgrade_
    # mock.html) - stays exactly as already live, word for word.
    "portfolio.stress.bounds_dd_label": "Shallowest drawdown, any mix of these tickers",
    "portfolio.stress.bounds_dd_note": "found across that same set of combinations",
    # Part 30 (30.5, 11 Sep 2026 audit): new third reference tile -
    # best ratio of full-period annualised return to max drawdown.
    "portfolio.stress.bounds_bal_label": "Best balance (return per unit of drawdown)",
    "portfolio.stress.bounds_bal_note": (
        "the mix with the best ratio of replayed return to max "
        "drawdown - usually the most informative reference of the three"
    ),
    "portfolio.stress.bounds_mix_toggle": "Show the mix that reached this",
    # Part 30 (hindsight caveat, 11 Sep 2026 audit): one sentence
    # appended to the existing footnote - the base sentence is
    # unchanged (unbadged in the mock).
    "portfolio.stress.bounds_footnote": (
        "No mix is auto-filled for you - set your own weights below and "
        "watch the table update. *The best mix for the last 15 years is "
        "not necessarily the best for the next 15.*"
    ),
    # Part 50 (50.2, clarity fix): the three tiles above said "full
    # period" with no number while the comparison table's own replay
    # row says "10y" - read side by side they looked like the same
    # window. This appends the ACTUAL span of the shared replay history
    # _optimize_rebalance_weights used (computed from real data, not a
    # guess) to each tile's own sublabel.
    "portfolio.stress.bounds_span_note": "over the whole ~{years}y replay",
    "portfolio.stress.bounds_vs_table_window_caption": (
        "The tiles above replay the full shared history; this table's "
        "replay row uses 10 years — different windows give different numbers."
    ),
    "portfolio.stress.optimizer_computing": "Finding the best and worst mixes for these tickers…",
    # Part 30 (30.1, 11 Sep 2026 audit): "Scale my numbers to 100%"
    # button, next to Reset - rescales the user's own currently-typed
    # ratios so they sum to exactly 100.0, never invents a weight.
    "portfolio.stress.rebalance_scale_button": "Scale my numbers to 100% ↺",
    "portfolio.stress.rebalance_scale_caption": (
        "Scale keeps your own ratios and just fixes the arithmetic - "
        "e.g. 40 / 30 / 27.5 (total 97.5%) becomes 41.0 / 30.8 / 28.2."
    ),
    # Part 30 (30.2, 11 Sep 2026 audit): dollar buy/sell chips under the
    # comparison table, shown only once the mix has actually been
    # edited (nothing renders at rest).
    "portfolio.stress.rebalance_dollar_chips_caption": (
        "What this change means in dollars (difference to your current holdings):"
    ),
    "portfolio.stress.rebalance_chip_buy": "buy",
    "portfolio.stress.rebalance_chip_sell": "sell",
    # Part 30 (30.3, 11 Sep 2026 audit): states the sell total as a
    # fact only - never estimates tax/CGT/the toll itself, that's The
    # Toll's own job with the user's real cost bases. {toll_tab} is the
    # existing portfolio.tab_switch string ("🪙 The Toll") - My
    # Portfolio's own st.tabs() has no query-param/session-state deep-
    # link mechanism the way the Tools hub's ?tool= does, so this
    # names the tab in bold rather than building new link plumbing for
    # a single caption (per the instruction's own fallback rule).
    "portfolio.stress.rebalance_toll_caption": (
        "Carrying out this change would mean selling {total} of holdings "
        "- selling has a real cost (CGT + brokerage). Price the toll in "
        "{toll_tab}."
    ),
    "portfolio.stress.rebalance_weight_total": "Total: {total}% (must be 100% to compare)",
    # Fix (9 Sep 2026, owner-reported "rebalancing not working"): the
    # comparison table used to just silently disappear once the total
    # drifted off 100%, with the caption above as the only explanation -
    # easy to miss mid-edit. These render as a proper st.warning banner
    # right where the vanished table used to be, naming the exact
    # direction and size of the fix needed.
    "portfolio.stress.rebalance_weight_over_banner": (
        "Total is {total}% - that's {diff} percentage points over 100%. Reduce "
        "one or more of the weights below by a total of {diff} to see the comparison."
    ),
    "portfolio.stress.rebalance_weight_under_banner": (
        "Total is {total}% - that's {diff} percentage points under 100%. Add "
        "{diff} more across the weights below to see the comparison."
    ),
    "portfolio.stress.rebalance_reset": "Reset to current weights",
    # Part 49: saved what-if mixes (save / load / rename / delete) for the
    # Rebalance sandbox - a saved mix is per (account, portfolio, name),
    # never touches the real portfolio, and never suggests weights (same
    # two captions above, unchanged). Wording below deliberately mirrors
    # _render_portfolio_switcher's own plain-English phrasing (Enter a
    # name. / duplicate-name / two-step delete confirm) for consistency,
    # but as real translatable keys - that switcher itself has no i18n by
    # its own documented precedent, which doesn't apply here.
    "portfolio.stress.rebalance_mixes_caption": "Saved mixes · {scope}",
    "portfolio.stress.rebalance_mixes_scope_named": "this portfolio ({name})",
    "portfolio.stress.rebalance_mixes_scope_all": "all portfolios (combined)",
    "portfolio.stress.rebalance_mixes_save_chip": "\U0001F4BE Save current sliders as…",
    "portfolio.stress.rebalance_mixes_chip_label": "{name} · saved {date}",
    "portfolio.stress.rebalance_mixes_save_name_placeholder": "e.g. Rate-cut scenario",
    "portfolio.stress.rebalance_mixes_save_button": "Save",
    "portfolio.stress.rebalance_mixes_cancel_button": "Cancel",
    "portfolio.stress.rebalance_mixes_name_empty_error": "Enter a name.",
    "portfolio.stress.rebalance_mixes_duplicate_error": 'You already have a mix named "{name}".',
    "portfolio.stress.rebalance_mixes_cap_reached": (
        "You've reached the 10-mix limit for this portfolio — delete one "
        "under Manage before saving a new one."
    ),
    "portfolio.stress.rebalance_mixes_save_success": 'Saved "{name}".',
    "portfolio.stress.rebalance_mixes_manage_toggle": "✏ Manage",
    "portfolio.stress.rebalance_mixes_manage_none_loaded": "Load a mix above to rename or delete it.",
    "portfolio.stress.rebalance_mixes_rename_label": "Rename to",
    "portfolio.stress.rebalance_mixes_rename_button": "Rename",
    "portfolio.stress.rebalance_mixes_rename_success": 'Renamed to "{name}".',
    "portfolio.stress.rebalance_mixes_delete_button": 'Delete "{name}"…',
    "portfolio.stress.rebalance_mixes_delete_confirm_warning": 'Delete "{name}"? This can\'t be undone.',
    "portfolio.stress.rebalance_mixes_delete_confirm_yes": "Yes, delete",
    "portfolio.stress.rebalance_mixes_delete_cancel": "Cancel",
    "portfolio.stress.rebalance_mixes_delete_success": 'Deleted "{name}".',
    "portfolio.stress.rebalance_mixes_ignored_caption": "No longer held, ignored: {tickers}",
    "portfolio.stress.rebalance_mixes_save_changes_button": '\U0001F4BE Save changes to "{name}"',
    "portfolio.stress.whatif_table_title": "Current vs what-if",
    "portfolio.stress.col_metric": "Metric",
    "portfolio.stress.col_current": "Current",
    "portfolio.stress.col_whatif": "What-if",
    "portfolio.stress.col_delta": "Δ",
    "portfolio.stress.metric_max_downside": "Max downside",
    "portfolio.stress.metric_max_upside": "Max upside",
    "portfolio.stress.metric_covid_replay": "COVID replay",
    "portfolio.stress.metric_covid_recovery": "COVID recovery",
    "portfolio.stress.metric_beta": "Beta",
    "portfolio.stress.metric_replayed_10y": "Replayed 10y return p.a.",
    # Mega-batch Part 13: 1-yr 5th-95th percentile simulated range - was
    # its own visually-distinct row (divider above, italic/dimmed
    # styling) below the historical what-if metrics, so it could never
    # be mistaken for another historical-replay fact (this one's a
    # model, not something that happened). Part 50 (50.3b, clarity fix):
    # the italic/dimmed treatment read as an afterthought rather than a
    # real comparison row - now rendered at the same visual weight as
    # the rows above it (still a Δ of "—", still model-not-fact - the
    # figure itself and how it's computed are both unchanged), with a
    # clearer label naming what it actually is.
    "portfolio.stress.metric_mc_range": "Monte Carlo range (1y, 5th–95th)",
    "portfolio.stress.per_holding_table_title": "Per-holding detail",
    "portfolio.stress.col_ticker": "Ticker",
    "portfolio.stress.col_weight": "Weight",
    "portfolio.stress.col_beta": "Beta",
    "portfolio.stress.col_worst_drawdown": "Worst drawdown (15y)",
    "portfolio.stress.col_best_12m": "Best 12 months",
    "portfolio.stress.monte_carlo_title": "Monte Carlo (1-year band)",
    # Part 50 (50.3a, clarity fix): this always-open box simulates the
    # CURRENT portfolio only - the sandbox above already has its own
    # what-if Monte Carlo row (metric_mc_range, just above), and the two
    # were easy to conflate since both are labelled "Monte Carlo".
    "portfolio.stress.monte_carlo_current_only_caption": (
        "Simulates your CURRENT holdings — the sandbox's what-if mix has "
        "its own Monte Carlo row in the comparison above."
    ),
    "portfolio.stress.monte_carlo_band_line": (
        "5th-95th percentile: {p5}% to {p95}% (A\\${p5_value} to A\\${p95_value})"
    ),
    "portfolio.stress.monte_carlo_p5_sublabel": "5th pct - 1 year in 20 worse",
    "portfolio.stress.monte_carlo_p95_sublabel": "95th pct - 1 year in 20 better",
    "portfolio.stress.monte_carlo_median_label": "median {pct}%",
    "portfolio.stress.monte_carlo_hist_caption": (
        "Where the 5,000 simulated years landed - most cluster near the middle, "
        "the marked edges cut off the extreme 5% on each side."
    ),
    # Part 29 (29.2 - transparency caption, 10 Sep 2026 audit): holdings
    # with under 12 months of history are silently dropped from the
    # simulation, and the shared-history window is capped by the
    # youngest included holding - neither was visible before. Renders
    # right under monte_carlo_hist_caption above, main Stress Test MC
    # section only (not the compact Switch Analyzer embed). Omitted
    # gracefully (see app.py) for a cached result predating this key.
    "portfolio.stress.monte_carlo_built_from_partial": (
        "Simulated from {n} of your {m} holdings (the rest lack 12 months "
        "of history), over {k} months of shared monthly history."
    ),
    "portfolio.stress.monte_carlo_built_from_all": (
        "Simulated from all {n} holdings, over {k} months of shared "
        "monthly history."
    ),
    # Part 29 (29.1 - guard coverage, 10 Sep 2026 audit): the same
    # >25%-excluded-by-value guard that already suppresses the headline
    # cards/drawdown-runup charts now also covers this section - see
    # app.py's _suppress_headline check around the Monte Carlo box.
    "portfolio.stress.monte_carlo_suppressed": (
        "Simulation suppressed: {pct}% of the portfolio's value "
        "({tickers}) is currently excluded for a data fault, so a "
        "simulation of the remainder would not represent the whole "
        "portfolio."
    ),
    # Part 29 (29.4 - bootstrap sampling, 10 Sep 2026 audit): reworded -
    # the simulation now resamples actual historical months (preserving
    # real cross-holding correlation and fat tails) rather than drawing
    # from a fitted multivariate-normal model. "Not a prediction." kept
    # verbatim at the end per the owner's audit instruction.
    "portfolio.stress.monte_carlo_caption": (
        "5,000 simulated years resampled from your holdings' own "
        "historical months. Based on the past behaving like the future - "
        "which it may not. Not a prediction."
    ),
    # Part 50 (50.1) - "Deploy new money with this mix": a collapsed
    # expander in the rebalance sandbox, directly under the Current-vs-
    # What-if table. Pure arithmetic over inputs already on the page
    # (current $ per holding, the mix %, each ticker's last close from
    # the same `histories` already fetched) - no new fetch, no engine
    # touched, and it never writes to the portfolio or anywhere else.
    "portfolio.stress.newmoney_expander_title": "\U0001F4B5 Deploy new money with this mix",
    "portfolio.stress.newmoney_deposit_label": "New money to invest (AUD)",
    "portfolio.stress.newmoney_mode_label": "Allocation mode",
    "portfolio.stress.newmoney_mode_a": "Split by mix %",
    "portfolio.stress.newmoney_mode_b": "Top up toward mix",
    "portfolio.stress.newmoney_mode_c": "Target original allocation",
    # TASK 73 (Director-directed, owner-approved, 22 Nov 2026): one
    # explanation per mode (How it works / a live Example / Use it when),
    # replacing the old shared newmoney_mode_caption and the old
    # newmoney_method_b_caption/newmoney_method_c_caption - see
    # _newmoney_explanation()'s own docstring in app.py for how these are
    # assembled (the *_example/*_example_over/*_example_capped/
    # *_example_tail fragments are joined conditionally, never shown as
    # raw template text with unfilled brackets).
    "portfolio.stress.newmoney_explain_a_how": (
        "How it works: The new money is split exactly by your mix "
        "percentages. What you already hold is ignored."
    ),
    "portfolio.stress.newmoney_explain_a_example": (
        "Example: {h1} is {mix1}% of the mix, so it gets {mix1}% × "
        "{deposit} = {buy1}."
    ),
    "portfolio.stress.newmoney_explain_a_example_over": (
        " {h2} gets {mix2}% = {buy2}, even though it's already above "
        "its target weight."
    ),
    "portfolio.stress.newmoney_explain_a_use": (
        "Use it when: you want to keep buying in the same proportions "
        "every time. It doesn't fix holdings that have drifted away "
        "from the mix."
    ),
    "portfolio.stress.newmoney_explain_b_how": (
        "How it works: 1) Your portfolio's value today plus the new "
        "money is the new total: {hold_now_total} + {deposit} = "
        "{new_total}. 2) Each holding's target = its mix % × that "
        "total. 3) The money goes only to holdings worth less than "
        "their target today, in proportion to how far below they are. "
        "Holdings already at or above target get nothing. Nothing is "
        "sold."
    ),
    "portfolio.stress.newmoney_explain_b_example": (
        "Example: {h1}'s target is {mix1}% × {new_total} = {target1}. "
        "You hold {hold1}, so it's {gap1} short."
    ),
    "portfolio.stress.newmoney_explain_b_example_over": (
        " {h2}'s target is {target2}, but you hold {hold2}, so it's "
        "already over and gets {zero}."
    ),
    "portfolio.stress.newmoney_explain_b_example_capped": (
        " The gaps add up to {gaps_total}, more than the {deposit} "
        "available, so each gets the same share of its gap (about "
        "{pct}%)."
    ),
    "portfolio.stress.newmoney_explain_b_example_tail": " {h1} gets {buy1}.",
    "portfolio.stress.newmoney_explain_b_use": (
        "Use it when: you want the portfolio's current value to end "
        "up as close to the mix as possible."
    ),
    "portfolio.stress.newmoney_explain_c_how": (
        "How it works: 1) What you've invested so far plus the new "
        "money is the new total: {invested_total} + {deposit} = "
        "{new_total}. 2) Each holding's target = its mix % × that "
        "total. 3) The money goes only to holdings where you've put in "
        "less than their target, in proportion to how far short they "
        "are. Price moves are ignored: a holding that fell isn't "
        "topped up just because it fell."
    ),
    "portfolio.stress.newmoney_explain_c_example": (
        "Example: {h1}'s target is {mix1}% × {new_total} = {target1}. "
        "You've invested {inv1}, so it's {gap1} short."
    ),
    "portfolio.stress.newmoney_explain_c_example_over": (
        " {h2} is {pl2} but you've already invested {inv2}, more than "
        "its {target2} target, so it gets {zero}."
    ),
    "portfolio.stress.newmoney_explain_c_example_capped": (
        " The gaps add up to {gaps_total}, more than the {deposit} "
        "available, so each gets about {pct}% of its gap."
    ),
    "portfolio.stress.newmoney_explain_c_example_tail": " {h1} gets {buy1}.",
    "portfolio.stress.newmoney_explain_c_use": (
        "Use it when: you want your money put in to match the mix, "
        "whatever each holding has done since. Its \"Market weight "
        "after\" column will differ from the mix, because prices have "
        "moved."
    ),
    "portfolio.stress.newmoney_pl_up": "up {pct}%",
    "portfolio.stress.newmoney_pl_down": "down {pct}%",
    "portfolio.stress.newmoney_col_holding": "Holding",
    "portfolio.stress.newmoney_col_mix_pct": "Mix %",
    "portfolio.stress.newmoney_col_invested": "You invested",
    "portfolio.stress.newmoney_col_hold_now": "You hold now",
    "portfolio.stress.newmoney_col_target": "Target after deposit",
    "portfolio.stress.newmoney_col_gap": "Gap",
    "portfolio.stress.newmoney_col_target_invested": "Target invested",
    "portfolio.stress.newmoney_col_gap_to_target": "Gap to target",
    "portfolio.stress.newmoney_col_buys": "This deposit buys",
    "portfolio.stress.newmoney_col_units": "≈ Units @ last close",
    "portfolio.stress.newmoney_col_weight_after": "Weight after",
    "portfolio.stress.newmoney_col_invested_weight_after": "Invested weight after",
    "portfolio.stress.newmoney_col_market_weight_after": "Market weight after",
    "portfolio.stress.newmoney_col_total": "Total",
    "portfolio.stress.newmoney_gap_over": "over",
    "portfolio.stress.newmoney_unallocated_caption": "Unallocated cash: {amount}",
    "portfolio.stress.newmoney_missing_cost_basis_warning": (
        "No recorded cost basis for: {tickers}. Target original "
        "allocation needs a real \"You invested\" figure for every "
        "holding - a $0 cost basis would make the whole deposit look "
        "like pure gap and badly over-allocate to it. This mode is "
        "switched off until a buy price/shares is saved for {tickers} on "
        "the Holdings tab; use Split by mix % or Top up toward mix in "
        "the meantime."
    ),
    "portfolio.stress.newmoney_disclosure_caption": (
        "units rounded down · brokerage not modelled (see {toll_tab} for "
        "the real cost of trades) · a described calculation from your "
        "inputs, not a recommendation to buy anything."
    ),
    "portfolio.stress.newmoney_zero_caption": "Enter an amount above to see what it would buy.",
    "portfolio.stress.newmoney_invested_caption": (
        "\"You invested\" is your recorded cost basis (shares × buy price) "
        "for each holding, and the % beneath it is its gain/loss since then. "
        "If you've bought into a position more than once, this reflects "
        "only the shares/buy price currently saved for it, not a running "
        "average of every purchase."
    ),
    "portfolio.stress.footer_caption": (
        "Correlations rise in severe panics; the replays capture this (it "
        "happened in the data), the grid and simulation partly understate it."
    ),
    "portfolio.stress.window.gfc": "GFC",
    "portfolio.stress.window.q4_2018": "2018 Q4",
    "portfolio.stress.window.covid": "COVID crash",
    "portfolio.stress.window.rate_shock_2022": "2022 rate shock",
    "portfolio.stress.window.post_gfc": "Post-GFC rebound",
    "portfolio.stress.window.melt_up_2016_17": "2016-17 melt-up",
    "portfolio.stress.window.covid_recovery": "COVID recovery",
    "portfolio.stress.window.ai_rally_2023_24": "2023-24 AI rally",
    "portfolio.stress.na": "—",

    # SECTION B, COMMIT B4 of instruction_top200_amendments_and_
    # currency_view.md (5 Oct 2026): the currency-exposure table beside
    # the stress test.
    "portfolio.currency_exposure.heading": "Currency exposure",
    "portfolio.currency_exposure.col_currency": "Currency",
    "portfolio.currency_exposure.col_value": "Value",
    "portfolio.currency_exposure.col_share": "Share of portfolio",
    "portfolio.currency_exposure.col_rate_vs_average": "Rate vs. 10-year average",
    "portfolio.currency_exposure.col_scenario_average": "If the rate reverts to average",
    "portfolio.currency_exposure.col_scenario_plus": "If the rate reaches +1σ",
    "portfolio.currency_exposure.col_scenario_minus": "If the rate falls to -1σ",
    "portfolio.currency_exposure.not_available": "not available",
    "portfolio.currency_exposure.total_foreign_label": "Total foreign holdings",
    "portfolio.currency_exposure.caption": (
        "Counted by the currency each holding is priced in. Funds listed in one "
        "country that hold assets in another (for example an Australian-listed fund "
        "of US shares) are counted in their listing currency here, although their "
        "value also moves with the exchange rate."
    ),

    # Mega-batch Part 17: "Switch Analyzer" tab - opportunity-cost of
    # selling holding A to buy candidate B, once the real toll of selling
    # (CGT + brokerage) is accounted for. See switch_analyzer_engine.py
    # for every formula behind these strings.
    # Fix #3b (owner, from live screenshots): renamed from "Switch
    # Analyzer" to "Value Opportunity" everywhere the public sees it -
    # internal key/module names ("portfolio.switch.*", switch_analyzer_
    # engine.py) intentionally stay as-is (no data migration for a label).
    # Owner's picks (7 Sep): renamed AGAIN, from "Value Opportunity" to
    # "The Toll" (exact spelling per the owner's own instruction) -
    # same rule: internal key/module names stay untouched, only the
    # display text every visitor sees changes.
    "portfolio.tab_switch": "\U0001FA99 The Toll",
    "portfolio.switch.combined_view_note": (
        "Pick one portfolio above (not \"All portfolios\") to use The Toll - "
        "it needs a single portfolio's own tax rate/brokerage settings and cost bases."
    ),
    "portfolio.switch.empty": "Add a holding with a live price to use The Toll.",
    "portfolio.switch.intro_caption": (
        "A factual opportunity-cost calculator, never a recommendation: selling a holding "
        "to buy something else costs real money first (capital-gains tax + brokerage on "
        "both trades) - this shows what the new position would need to out-earn every "
        "year just to make up for that cost, based on this site's own fair-value estimates."
    ),
    "portfolio.switch.settings_title": "The Toll settings",
    "portfolio.switch.settings_caption": (
        "Your marginal tax rate and flat brokerage fee per trade, for this portfolio only. "
        "Used only for the calculations on this tab - never shared, never sent to the API/MCP."
    ),
    "portfolio.switch.settings_tax_rate": "Marginal tax rate (%)",
    "portfolio.switch.settings_brokerage": "Brokerage per trade (A$)",
    "portfolio.switch.settings_save": "Save settings",
    "portfolio.switch.settings_saved": "Settings saved.",
    # Owner review round fix #3: compact one-line settings summary shown
    # once tax rate/brokerage are set, replacing the always-open settings
    # expander per the approved mock's "Settings: marginal tax 39% ·
    # brokerage $20/trade ✎" single-line convention.
    "portfolio.switch.settings_summary": "{tax}% tax &middot; A\\${brokerage}/trade",
    "portfolio.switch.settings_missing": (
        "Enter and save your tax rate and brokerage above before running an analysis - "
        "this tool never guesses either one."
    ),
    "portfolio.switch.pair_title": "Pick a pair",
    "portfolio.switch.from_label": "Sell (a holding you're considering selling)",
    # Fix #3b, 2nd addendum ("easy input"): the free-text Yahoo-format
    # ticker BOX is replaced by a searchable ticker+company-name dropdown
    # (_switch_universe_options()/the "sw_to_select" widget, with a
    # pasted exact ticker still accepted via accept_new_options) - only
    # the INPUT WIDGET changes; the live-price lookup pipeline below it
    # (fetch_snapshot/lookup_btn/lookup_not_found) is unchanged, so those
    # keys are still in active use.
    "portfolio.switch.to_label": "New opportunity",
    "portfolio.switch.to_placeholder": "Search by ticker or company name…",
    "portfolio.switch.lookup_btn": "Look up",
    "portfolio.switch.lookup_not_found": (
        "Couldn't find price data for {ticker} - double-check the ticker (Yahoo format, "
        "e.g. CSL.AX for ASX, AAPL for Nasdaq)."
    ),
    "portfolio.switch.years_label": "Holding period to analyse (years)",
    "portfolio.switch.iv_unavailable": (
        "No fair-value estimate is available for {ticker} yet, so the expected-return side "
        "of this analysis can't be computed - the toll (bridge) figures below still stand on "
        "their own."
    ),
    "portfolio.switch.source_hand_built": "\U0001F4DA hand-built research",
    "portfolio.switch.source_auto": "\U0001F916 nightly model estimate",
    "portfolio.switch.side_by_side_title": "Side by side",
    "portfolio.switch.col_position": "Position",
    "portfolio.switch.col_price": "Price",
    "portfolio.switch.col_fair_value": "Fair value",
    "portfolio.switch.col_source": "Source",
    "portfolio.switch.col_upside": "Upside to fair value",
    "portfolio.switch.col_expected_return": "Implied return over {years}y",
    # Owner review round fix #3: the approved mock's side-by-side card adds
    # Quality (already-fetched nightly-model field, no new network call)
    # and correlation-to-rest (already computed for the flag strip below,
    # here just also shown as a plain reading for both sides). Moat is
    # deliberately NOT added - sourcing it for an arbitrary candidate
    # ticker not already in the portfolio's own cached moat computation
    # would need a new per-pageview moat_engine call, which the shared
    # rules for this batch rule out; flagged in this part's own report.
    "portfolio.switch.col_quality": "Quality",
    "portfolio.switch.col_correlation": "Correlation to rest of portfolio",
    # Fix #3b: the side-by-side card is now a colour-coded HTML table
    # (green = the stronger reading of each row) rather than a bare
    # st.dataframe grid - this is its own caption explaining the colour
    # convention, matching the mock's own caption line.
    "portfolio.switch.side_by_side_caption": (
        "Green marks the stronger reading of the pair on each row (lower is stronger for "
        "correlation - it means less overlap with the rest of the portfolio). This cuts both "
        "ways - it's just as useful for showing a switch is a bad idea as a good one."
    ),
    "portfolio.switch.bridge_title": "The switching toll",
    "portfolio.switch.bridge_caption": (
        "Selling {ticker} triggers this before a dollar of it can be redeployed into the new "
        "position."
    ),
    "portfolio.switch.bridge_value": "Sale value (V)",
    "portfolio.switch.bridge_cost_base": "Cost base (C)",
    "portfolio.switch.bridge_gain": "Capital gain",
    "portfolio.switch.bridge_discount_applied": "12-month CGT discount applied (50% of gain taxable)",
    "portfolio.switch.bridge_discount_not_applied": "No 12-month CGT discount (held under 12 months, full gain taxable)",
    "portfolio.switch.bridge_taxable_gain": "Taxable gain",
    "portfolio.switch.bridge_tax": "Tax ({rate}%)",
    "portfolio.switch.bridge_brokerage": "Brokerage (sell + buy, {each} each)",
    "portfolio.switch.bridge_proceeds": "Proceeds after toll (P)",
    "portfolio.switch.bridge_toll_pct": "Toll = {pct}% of the position's value",
    "portfolio.switch.bridge_formula_title": "How the annualised toll (Z) is worked out",
    "portfolio.switch.bridge_formula": (
        "Z = (V ÷ P) ^ (1/N) − 1, where N is the {years}-year holding period above. "
        "This is the constant annual return the new position must out-earn the old one by, "
        "over N years, just to close the gap the toll opened up."
    ),
    "portfolio.switch.bridge_z_line": "Annualised toll (Z): {pct}%/yr over {years} years",
    "portfolio.switch.bridge_tile_caption": "{ticker} - if price reaches its {iv} fair value in {years}y",
    "portfolio.switch.bridge_tile_toll_caption": "The toll (tax + brokerage, {years}y)",
    "portfolio.switch.bridge_tile_net_label": "NET, on the model's numbers",
    "portfolio.switch.bridge_tile_net_hurdle_passes": "the switch clears its own hurdle",
    "portfolio.switch.bridge_tile_net_hurdle_fails": "the switch falls short of its own hurdle",
    # Fix #3b, item 4 ("never open on an error state"): when a chosen
    # ticker has no fair value at all (not even the 🤖 fallback - e.g. an
    # ETF like GOLD.AX), the tile row still renders (with "-" placeholders)
    # instead of vanishing, plus this one plain-English line.
    "portfolio.switch.bridge_tile_no_iv_note": (
        "{ticker} has no fair-value estimate yet, even from the nightly model - showing the "
        "switch toll only."
    ),
    "portfolio.switch.bridge_returns_source_title": "Where the two implied returns come from:",
    "portfolio.switch.bridge_returns_source_line": (
        "{ticker}: price {price} → fair value {iv} = {multiple}× over {years}y → {pct}%/yr"
    ),
    # Mega-batch Part 32.1 ("runway to fair value" graphic, owner-approved
    # mock: toll_z_flip_final_mock.html, card 1) - draws the SAME two
    # implied-return lines above as two horizontal tracks, plus the
    # existing verdict's own spread/Z/net numbers as a green/yellow/teal
    # "edge" row underneath. No new engine outputs - purely a picture of
    # numbers already on the page (see _switch_runway_svg_html, app.py).
    "portfolio.switch.runway_edge_label": "The edge",
    "portfolio.switch.runway_gap_text": "{pct}%/yr return gap",
    "portfolio.switch.runway_net_text": "= {pct}%/yr net, after the toll",
    "portfolio.switch.runway_key_caption": (
        "runway = today's price → your fair value, compressed into the holding period · "
        "yellow = the toll, annualised"
    ),
    "portfolio.switch.runway_caption": (
        "Filled bar = today's price; the track's full length = your fair value. The bottom "
        "row is the whole verdict in one line: return gap − toll = net edge. Values recompute "
        "from the same engine outputs already on the page."
    ),
    "portfolio.switch.twelve_month_chip": (
        "Selling now forgoes the 12-month CGT discount: tax would be A\\${tax_now} now vs "
        "A\\${tax_later} after {days} more day(s) (assuming the same sale value) - a "
        "difference of A\\${extra}."
    ),
    # Owner review round fix #3: the mirror-image confirmation chip for a
    # position that's ALREADY past 12 months (the approved mock's third
    # flag chip, "Held > 12 months - CGT discount already applies").
    # Built from switch_analyzer_engine.toll_without_discount() - the same
    # function twelve_month_chip's own counterfactual already calls, just
    # used in the other direction (see that function's own docstring:
    # "...or vice versa").
    "portfolio.switch.flag_twelve_month_confirmed": (
        "Held over 12 months - the CGT discount already applies. Selling before {date} "
        "would have meant A\\${tax_without} tax instead of A\\${tax_with} - a toll of "
        "≈{pct}%/yr instead of today's {pct_actual}%/yr."
    ),
    "portfolio.switch.verdict_title": "Verdict",
    "portfolio.switch.verdict_passes": (
        "Based on this model's own fair-value estimates, {to_ticker} is estimated to out-earn "
        "{from_ticker} by ≈{spread}%/yr over {years} years - clearing the {toll}%/yr "
        "switching toll by ≈{margin}%/yr."
    ),
    "portfolio.switch.verdict_fails": (
        "Based on this model's own fair-value estimates, {to_ticker} is estimated to out-earn "
        "{from_ticker} by ≈{spread}%/yr over {years} years - short of the {toll}%/yr "
        "switching toll by ≈{margin}%/yr."
    ),
    "portfolio.switch.verdict_no_iv": (
        "Not enough fair-value data on one or both tickers to compare expected returns - only "
        "the toll (above) can be shown for this pair."
    ),
    # Fix #3b, item 2: the verdict is now a full styled card with a bold
    # ONE-LINE lead sentence (verdict_lead_*) above the existing detail
    # sentence (verdict_passes/verdict_fails, unchanged), plus a muted
    # disclaimer line at the bottom - matching the mock's "■ The bottom
    # line of these numbers" card structure.
    "portfolio.switch.verdict_lead_passes": "This switch clears its own hurdle by ≈{margin}%/yr.",
    "portfolio.switch.verdict_lead_fails": "This switch falls short of its own hurdle by ≈{margin}%/yr.",
    "portfolio.switch.verdict_disclaimer": (
        "A description of the comparison above - not a recommendation to buy, sell, or hold. "
        "Change the inputs and this recomputes. \U0001F4DA = hand-built research fair value · "
        "\U0001F916 = nightly model estimate (fallback)."
    ),
    "portfolio.switch.flip_title": "When would this flip?",
    # Mega-batch Part 32.2: reworded to plain words per the owner-approved
    # mock (toll_z_flip_final_mock.html, card 2) - the N* formula that
    # used to sit inline here MOVES into flip_formula below, shown via an
    # ⓘ popover on this box instead (same _info_popover_trigger affordance
    # used elsewhere on the tab).
    "portfolio.switch.flip_body": (
        "Holding today's estimated ≈{spread}%/yr return edge steady, the switch earns back "
        "its toll after about {n} years — sell earlier and the toll wins; hold longer and "
        "you're ahead."
    ),
    "portfolio.switch.flip_never": (
        "With today's estimated return edge at or below zero, a longer holding period alone "
        "never makes this switch break even - the edge itself would need to turn positive first."
    ),
    "portfolio.switch.flip_formula": (
        "N* = ln(V ÷ P) ÷ ln(1 + spread). V is the sale value before tax/brokerage, P is what's "
        "left after the toll, and spread is today's estimated annual return edge (the "
        "candidate's implied return minus the held ticker's implied return). Solving for N* "
        "gives the number of years at which the annualised toll would exactly equal that edge."
    ),
    # Mega-batch Part 32.2: "the race" chart, directly under the ⏳ box -
    # $10,000 kept vs $10,000 switched, both lines built from the SAME
    # implied returns and toll_pct_of_value already on the page (see
    # _switch_race_svg_html, app.py). The crossing marker is placed at
    # the SAME N the ⏳ box states (switch_analyzer_engine.break_even_
    # years, taken verbatim - never re-derived from the drawn curves).
    "portfolio.switch.race_label": "The race",
    "portfolio.switch.race_subtitle": "\\$10,000 kept vs \\$10,000 switched:",
    "portfolio.switch.race_kept_label": "kept in {ticker}",
    "portfolio.switch.race_switched_label": "switched → {ticker}",
    "portfolio.switch.race_starts_lower_note": "starts lower — the toll is paid up front",
    "portfolio.switch.race_breakeven_label": "break-even ≈ {n}y",
    "portfolio.switch.race_xaxis_label": "years after the switch",
    "portfolio.switch.race_yaxis_label": "value",
    "portfolio.switch.race_caption": (
        "Both lines compound the same two implied returns already shown above; the switched "
        "line starts one toll lower. The crossing is the break-even the hourglass names. Not "
        "a prediction — a projection of your own fair-value inputs."
    ),
    "portfolio.switch.race_caption_never": (
        "Both lines compound the same two implied returns already shown above; the switched "
        "line starts one toll lower. Within this {years}-year window the two lines never "
        "cross - the switch hasn't earned back its toll yet. Not a prediction — a projection "
        "of your own fair-value inputs."
    ),
    "portfolio.switch.race_desc_kept": "Kept in {ticker}: starts at \\$10,000.00, ends at \\${end}.",
    "portfolio.switch.race_desc_switched": "Switched to {ticker}: starts at \\${start}, ends at \\${end}.",
    "portfolio.switch.race_desc_crossing": "The two lines cross at about {n} years.",
    "portfolio.switch.race_desc_no_crossing": "The two lines do not cross within this {years}-year window.",
    "portfolio.switch.flags_title": "Things worth checking before reading the verdict",
    "portfolio.switch.flag_concentration": (
        "Buying the full position would make {ticker} ≈{pct}% of the portfolio's value - "
        "above the {threshold}% level this tab flags as concentrated."
    ),
    "portfolio.switch.flag_correlation": (
        "{ticker}'s price history is highly correlated ({corr}) with the rest of the "
        "portfolio - it may add less diversification than it appears to."
    ),
    "portfolio.switch.flag_stale_a": "{ticker}'s data may be stale - {detail}.",
    "portfolio.switch.flag_stale_b": "{ticker}'s data may be stale - {detail}.",
    "portfolio.switch.flag_terminated": (
        "Research on {ticker} was terminated{reason} - see the Research page before treating "
        "its fair value as current."
    ),
    "portfolio.switch.trim_title": "Or trim instead of switching fully",
    "portfolio.switch.trim_caption": (
        "Move only part of the {from_ticker} position into {to_ticker} rather than all of it - "
        "brokerage is a flat fee either way, so a small trim pays proportionally more of it."
    ),
    "portfolio.switch.trim_slider": "Fraction of {ticker} to move",
    "portfolio.switch.trim_toll_line": "Toll on this trim: A\\${toll} ({pct}% of the trimmed amount)",
    "portfolio.switch.trim_blended_return": "Blended implied return after the trim: ≈{pct}%/yr",
    "portfolio.switch.trim_sim_title": "Simulated 1-year range after the trim",
    "portfolio.switch.trim_sim_unavailable": "Not enough shared price history to simulate this trim yet.",
    # Owner's picks (7 Sep), option 2A: the old single "1-yr range,
    # simulated (95%)" text/band row is replaced by one mini gradient
    # band per column (Keep everything / current slider % / Sell
    # everything) - see _switch_trim_range_bands_html (app.py).
    "portfolio.switch.trim_range_col_keep": "Keep everything",
    "portfolio.switch.trim_range_col_partial": "Sell {pct}%",
    "portfolio.switch.trim_range_col_full": "Sell everything",
    "portfolio.switch.trim_range_line": "{p5} ─ median {p50} ─ {p95}",
    "portfolio.switch.trim_range_caption": (
        "The shaded spread is the simulated one-year range; not a prediction."
    ),
    "portfolio.switch.trim_range_unavailable": "not enough data",
    # Fix #3b, 2nd addendum ("easy input"): quick-pick chips under the
    # searchable dropdown - one tap fills the "New opportunity" side.
    "portfolio.switch.quickpick_research_label": "\U0001F4DA Your research",
    "portfolio.switch.quickpick_scorers_label": "\U0001F319 Last night's top Value Scorers",
    # Addendum to Fix #3b: the three Plotly charts, one per card - dark
    # theme (paper/plot background transparent, same #c7d2e0 font colour
    # every other chart on the site already uses), plain-word axis
    # labels, EN/ES via these keys. Titles/labels only; the figures
    # themselves are built in _switch_bridge_bars_fig/_switch_crossover_
    # fig/_switch_trim_curve_fig (app.py), all three recomputing on
    # every input/horizon/trim change like the rest of the tab.
    "portfolio.switch.chart_bridge_title": "The verdict's arithmetic, at a glance",
    "portfolio.switch.chart_bridge_xaxis": "Implied return, per year",
    "portfolio.switch.chart_bridge_row_candidate": "{ticker} (the candidate)",
    "portfolio.switch.chart_bridge_row_incumbent": "{ticker} (what you hold)",
    "portfolio.switch.chart_bridge_row_toll": "The toll",
    "portfolio.switch.chart_bridge_row_net": "NET",
    # Part 33: negative/mixed-sign waterfall fix (owner picked Option A
    # of the mock) - the all-negative footnote (only shown when every
    # running total in the walk is <= 0) and the "Text description of
    # this chart" override stating the walk's running totals rather
    # than raw bar heights (see _switch_toll_waterfall_fig's call site).
    "portfolio.switch.chart_bridge_all_negative_footnote": (
        "everything below the 0% line works against the switch — this walk never gets above it"
    ),
    "portfolio.switch.chart_bridge_text_desc": (
        "Starts at {t1}%. After holding, {t2}%. After the toll, {t3}%. NET {net}%/yr."
    ),
    "portfolio.switch.chart_crossover_xaxis": "{ticker}'s share price",
    "portfolio.switch.chart_crossover_yaxis": "Net return, per year (after the toll)",
    "portfolio.switch.chart_crossover_flip_label": "flips at ≈{price}",
    "portfolio.switch.chart_crossover_today_label": "today's price",
    "portfolio.switch.chart_crossover_legend": "Net %/yr if {ticker} traded here",
    # Mega-batch Part 32.3: decision-zone tints + cushion label on this
    # same figure (see _switch_crossover_fig, app.py) - the existing
    # curve/marker/flip-line computation is untouched, these are purely
    # added shapes/annotations on top of it.
    "portfolio.switch.chart_crossover_zone_keep": "KEEPING {ticker} WINS",
    "portfolio.switch.chart_crossover_zone_switch": "THE SWITCH CLEARS",
    "portfolio.switch.chart_crossover_cushion_above": "${diff} of cushion (−{pct}%)",
    "portfolio.switch.chart_crossover_cushion_below": "${diff} below the flip (+{pct}% to clear)",
    "portfolio.switch.chart_crossover_caption": (
        "If {ticker} fell below ≈${flip} (about {pct}% under today), its own upside to your "
        "fair value would be big enough that switching away no longer pays. Everything right "
        "of the white line, the switch clears its toll."
    ),
    "portfolio.switch.chart_crossover_formula": (
        "The flip price solves expected_rerating_return(P, fair value, years) = the "
        "candidate's implied return minus today's annualised toll: P = fair value ÷ "
        "(1 + target return) ^ years. Left of the white line, {ticker}'s own upside to your "
        "fair value beats what the switch would net after its toll; right of it, the switch "
        "wins."
    ),
    "portfolio.switch.chart_trim_title": "Blended return as you trim",
    "portfolio.switch.chart_trim_xaxis": "Fraction sold, %",
    "portfolio.switch.chart_trim_yaxis": "Blended implied return, %/yr",
    "portfolio.switch.chart_trim_keep_label": "keep everything",
    "portfolio.switch.chart_trim_full_label": "sell 100%",

    # Next-batch instruction, Part 4: Rational Compounder page - company
    # shelf + verdict-first opener. Only the NEW opener strings this pass
    # introduces are covered here - the seven section names themselves
    # (Fundamentals, Value vs Book, ...) and everything each section
    # renders below were never i18n'd before this pass either and stay
    # out of scope, same as Part 1's own documented boundary.
    "research.kicker": "RATIONAL COMPOUNDER RESEARCH",
    # Mega-batch Part 9: shown instead of the shelf/detail view whenever
    # compounder_data.json hasn't been (re)built yet on this volume - a
    # brand new/empty volume now that the stale repo seed is gone, or the
    # short window right after an admin wipes it. Never a traceback.
    "research.not_ready": (
        "The hand-built research data is being rebuilt - back shortly."
    ),
    "research.shelf_title": "Hand-built research, one company at a time",
    "research.shelf_positioning": (
        "Every company below has a full, hand-written valuation and thesis "
        "behind it - not a screen, not a score: real analysis, updated as "
        "the underlying business changes."
    ),
    "research.housekeeping_snapshot": "Data snapshot: current ({date})",
    "research.housekeeping_prioritise": (
        "Want a stock prioritised? Say so via the Feedback button above."
    ),
    "research.rebuild_history_link": "See the model's rebuild history →",
    "research.card_sections_verdict": "{count}/{total} sections · written verdict ✓",
    "research.card_sections_no_verdict": "{count}/{total} sections · research in progress",
    "research.card_sections_terminated": "{count}/{total} sections · stopped",
    "research.card_updated": "Updated {date}",
    "research.card_position_held": "Held",
    "research.card_position_none": "No position",
    "research.card_cta": "View research →",
    "research.card_more": "… more",
    "research.card_less": "less",
    "research.back_to_shelf": "← All companies",
    "research.state2_caption": "Workbook: {date}",
    "research.deep_dive_xlink": "Open the automated Deep Dive →",
    "research.verdict_label": "The author's verdict",
    "research.no_verdict_text": "Written verdict not yet published for this company.",
    "research.key_number_price": "Price",
    "research.key_number_margin_of_safety": "Margin of safety",
    "research.key_number_roic": "ROIC",
    "research.key_number_roic_vs_wacc": "ROIC vs WACC",
    # Mega-batch Part 12: research status per company (in progress /
    # terminated) - a distinct badge + the owner's own stated reason, so
    # a deliberately-stopped writeup (risks found, not worth finalising)
    # never gets misread as merely "not started yet" via the generic
    # in-progress fallback.
    "research.terminated_badge": "⛔ Research terminated",
    "research.terminated_fallback_reason": (
        "Research stopped — see the sections for what was completed."
    ),
    # TASK 112: exit points on the Research page - owner-only.
    "exit.watchlist_title": "Exit watchlist",
    "exit.watchlist_caption": "only you can see this · prices from last night's scan (live where not scanned)",
    "exit.price_live_marker": "live",
    "exit.unit.div100": "price ÷100 (pence/pounds mismatch)",
    "exit.unit.mul100": "price ×100 (pence/pounds mismatch)",
    "exit.archived": "Archived snapshot ({label}): grade, DCF and upload date are that snapshot's own; the price is today's.",
    "exit.filter.all": "All ({n})",
    "exit.filter.near": "Approaching + exit zone ({n})",
    "exit.filter.empty": "No company is approaching its exit price right now.",
    "exit.col.company": "Company",
    "exit.col.grade": "Grade",
    "exit.col.dcf": "DCF",
    "exit.col.exit": "Exit price",
    "exit.col.price": "Price",
    "exit.col.rise": "Rise to exit",
    "exit.col.status": "Status",
    "exit.status.far": "Far",
    "exit.status.approaching": "Approaching",
    "exit.status.exit_zone": "Exit zone",
    "exit.status.stale": "Stale",
    "exit.status.no_price": "No price",
    "exit.status.no_dcf": "No DCF",
    "exit.status.set_grade": "Set grade",
    "exit.action.stale": "refresh this company's research",
    "exit.action.no_price": "live price not available right now",
    "exit.action.no_dcf": "DCF not available",
    "exit.action.set_grade": "set a grade to see an exit price",
    "exit.grade.A": "wonderful",
    "exit.grade.B": "good",
    "exit.grade.C": "ordinary/cyclical",
    "exit.headline": "Exit {price} · {grade} ({word}) {multiple}× DCF",
    "exit.headline_none": "Exit point",
    "exit.date_unknown": "upload date unknown",
    "exit.file_unknown": "unnamed file",
    "exit.tile.dcf": "DCF value",
    "exit.tile.price_vs_dcf": "Price vs DCF",
    "exit.tile.rise": "Rise to exit",
    "exit.tile.approach_from": "Approaching starts at",
    "exit.scale.price": "Price",
    "exit.scale.dcf": "DCF",
    "exit.scale.approaching": "Approaching",
    "exit.scale.exit": "Exit",
    "exit.guide": (
        "A Wonderful (durable moat, long runway) 2.0× · B Good (weaker moat or cyclical) 1.5× · "
        "C Ordinary/cyclical 1.0× · Exit = DCF × multiple · Far <90% · Approaching 90–100% · "
        "Exit zone ≥ exit: consider trimming · Stale: this company not refreshed in 12 months"
    ),
    # 📰 News tab (Rational Compounder tab row, Option B - tone dial +
    # grouped feed): compounder_ui.py's render_news_tab(). Every string
    # here is short static UI chrome, same class of text this module
    # already covers - see that function's own docstring for the data
    # source (portfolio_news_engine.analyze_holding_news(), the same
    # News Intelligence feeds Portfolio Health reads). The word "score"
    # is deliberately never used anywhere in this block - the dial reads
    # "tone", on purpose, everywhere it's named.
    "compounder.news.tab_label": "\U0001F4F0 News",
    "compounder.news.group_positive": "Positive",
    "compounder.news.group_neutral": "Neutral",
    "compounder.news.group_negative": "Negative",
    "compounder.news.tone_negative": "Negative",
    "compounder.news.tone_leans_negative": "Leans negative",
    "compounder.news.tone_neutral": "Neutral",
    "compounder.news.tone_leans_positive": "Leans positive",
    "compounder.news.tone_positive": "Positive",
    "compounder.news.dial_prefix": "NEWS TONE · 30d ·",
    "compounder.news.disclaimer": (
        "Automated read of headline wording — describes the headlines, "
        "not the company, and is not advice."
    ),
    "compounder.news.no_headlines": (
        "No recent headlines found for {ticker} in the last 30 days."
    ),
    "compounder.news.headline_count": "{n} headlines in the last 30 days",
    "compounder.news.info_button": "ⓘ",
    "compounder.news.info_text": (
        "Each headline is rated on a −2…+2 scale from its automated "
        "severity read (thesis-breaking −2, material or temporary −1, "
        "no clear signal 0, positive +2). The dial's needle sits at the "
        "plain average of those values across every headline about this "
        "company in the last 30 days — a bigger cluster of one tone "
        "pulls it further that way — bucketed back onto the five levels "
        "above. Headlines judged unrelated to the company are never "
        "counted."
    ),
    # Trading Cost tab (Commit 3, 23 Sep 2026, owner-requested): bid/ask
    # spread - one real recorded quote a day (quote_recorder.py, Commit
    # 1) plus a Corwin-Schultz high-low estimate for every other day
    # (trading_cost_engine.py, Commit 2). Gated behind ENABLE_TRADING_
    # COST (compounder_ui.TRADING_COST_ENABLED) - these keys exist site-
    # wide the moment this file deploys, same as every other feature's
    # own strings, but the tab itself only appears once that switch is on.
    "compounder.trading_cost.tab_label": "\U0001F4B1 Trading Cost",
    "compounder.trading_cost.why_matters": (
        "Bid-ask spread is a real cost of trading, on top of any "
        "brokerage fee — wider spreads mean a bigger gap between what "
        "you'd pay to buy and what you'd get selling right back out."
    ),
    # Section 1 — header meters (redesign, Sep 2026): "recorded" leads
    # once trading_cost_engine.RECORDED_LEADS_MIN_DAYS real sessions
    # exist in the window, demoting the estimate to a secondary "for
    # comparison" figure — see compounder_ui.render_trading_cost_tab().
    "compounder.trading_cost.meter_recorded_label": "Spread — recorded",
    "compounder.trading_cost.meter_recorded_caption": "latest recorded {datetime}",
    "compounder.trading_cost.meter_recorded_comment": (
        "Average of the real bid/ask spreads this site has recorded "
        "mid-session for this stock, as a percentage of the midpoint "
        "price. Recorded once per trading day, sampled 1pm-4pm "
        "market-local time, only when the market is confirmed open "
        "with real volume and the quote isn't frozen from the previous "
        "snapshot — a rejected or holiday day is skipped, never filled "
        "in with an estimate."
    ),
    "compounder.trading_cost.meter_estimate_secondary_label": "model estimate · for comparison",
    "compounder.trading_cost.meter_tracking_line": "tracking {offset} vs measured",
    "compounder.trading_cost.meter_recorded_progress": "{count} of {min_count} recorded sessions so far",
    "compounder.trading_cost.meter_band_tight": "Tight",
    "compounder.trading_cost.meter_band_noticeable": "Noticeable",
    "compounder.trading_cost.meter_band_wide": "Wide",
    "compounder.trading_cost.tile_spread_estimated": "Spread estimated (30d)",
    "compounder.trading_cost.tile_spread_estimated_comment": (
        "Average of the last 30 days' Corwin & Schultz (2012) high-low "
        "estimate — each day's figure is derived from that day and the "
        "day before it, from price alone, no bid/ask data needed, so "
        "it covers every day including before real recording began."
    ),
    "compounder.trading_cost.bid_ask_now_snapshot_label": "recorded {datetime}",
    "compounder.trading_cost.bid_ask_now_snapshot_label_alpaca": "recorded via Alpaca IEX, {datetime}",
    "compounder.trading_cost.bid_ask_now_stale_label": "last recorded {date}",
    "compounder.trading_cost.bid_ask_now_no_data": "No snapshot recorded yet",
    # Trading Cost Commit 4 (27 Sep 2026, owner-reported: PAYX/CPRT/AOS
    # all read as broken when the recorder was actually working fine -
    # the ticker just hadn't had a real reading land yet, or landed one
    # a quality gate rejected). Replaces the single ambiguous message
    # above in both places it was shown (the meter's own progress
    # caption and this "Bid & ask now" section) with the actual state -
    # NOT ON ROSTER already has its own plain message (not_in_roster_
    # note, Commit 2) and never reaches either of these two.
    "compounder.trading_cost.recording_status_not_yet_sampled": (
        "On the recording roster, not sampled yet — real quotes are "
        "captured on a rotating schedule (about 1 trading day in 5, "
        "mid-session), so there's no fixed date; the rotation shifts "
        "with this ticker's tier."
    ),
    "compounder.trading_cost.recording_status_rejected": (
        "Sampled, but the quote didn't pass the quality check "
        "({reason}) — no usable reading yet. It's retried on the next "
        "scheduled pass."
    ),
    "compounder.trading_cost.reject_reason_label.rejected_missing_or_nonpositive": "no usable bid/ask returned",
    "compounder.trading_cost.reject_reason_label.rejected_ask_le_bid": "ask wasn't above bid",
    "compounder.trading_cost.reject_reason_label.rejected_wide_spread": "spread looked implausibly wide",
    "compounder.trading_cost.reject_reason_label.rejected_price_off_mid": "last price was too far from the quote",
    "compounder.trading_cost.reject_reason_label.rejected_market_not_regular": "market wasn't in regular trading when sampled",
    "compounder.trading_cost.reject_reason_label.rejected_no_volume": "no trading volume signal",
    "compounder.trading_cost.reject_reason_label.rejected_frozen_quote": "quote looked frozen, unchanged from last time",

    # Section 2 — "What crossing it costs you" (Option B).
    "compounder.trading_cost.cost_heading": "What crossing it costs you",
    "compounder.trading_cost.cost_headline": (
        "Crossing the spread costs about {amount} each way on a "
        "{order} order of {ticker}."
    ),
    "compounder.trading_cost.cost_card_title": "{order} order",
    "compounder.trading_cost.cost_card_each_way": "{amount} each way",
    "compounder.trading_cost.cost_card_detail": (
        "round trip {round_trip} · {multiple_span} typical brokerage ({brokerage})"
    ),
    "compounder.trading_cost.cost_source_recorded": "the recorded spread",
    "compounder.trading_cost.cost_source_estimated": "the estimated spread ({days}-day average)",
    "compounder.trading_cost.cost_tip": (
        "\U0001F4A1 A limit order at the mid ({mid}) — instead of hitting "
        "the ask — would roughly halve this cost if it fills. On thin "
        "stocks patience is a fee discount. Described calculations "
        "from {source}, not a recommendation."
    ),
    "compounder.trading_cost.cost_caption_suffix": (
        "assumes filling at bid/ask; real fills vary with order size and depth."
    ),
    "compounder.trading_cost.cost_no_data": (
        "No spread available yet to price a trade for {ticker}."
    ),

    # Section 3 — "Bid & ask now" (Option A rail + Option C tiles).
    "compounder.trading_cost.bid_ask_now_title": "Bid & ask now",
    "compounder.trading_cost.rail_bid_label": "BID — sellers get",
    "compounder.trading_cost.rail_ask_label": "ASK — buyers pay",
    "compounder.trading_cost.rail_last_label": "last trade",
    "compounder.trading_cost.rail_spread_label": "spread",
    "compounder.trading_cost.rail_not_live_note": "sampled once per trading day — not a live quote.",
    "compounder.trading_cost.chip_tight": "TIGHT SPREAD",
    "compounder.trading_cost.chip_noticeable": "NOTICEABLE SPREAD",
    "compounder.trading_cost.chip_wide": "WIDE SPREAD",
    "compounder.trading_cost.tile_bid": "Bid",
    "compounder.trading_cost.tile_ask": "Ask",
    "compounder.trading_cost.tile_mid": "Mid",
    "compounder.trading_cost.tile_spread_dollar": "Spread",
    "compounder.trading_cost.tile_spread_pct": "Spread %",

    # Section 4 — history chart: fact vs estimate by shape/texture, not
    # colour alone (recorded_vs_estimated mock's own grammar).
    "compounder.trading_cost.chart_spread_title": "Spread, % of price",
    "compounder.trading_cost.legend_estimated": "Estimated — 10-day rolling average",
    "compounder.trading_cost.legend_recorded": "Recorded — measured mid-session",
    "compounder.trading_cost.recording_began_zone_label": "RECORDING BEGAN {date}",
    "compounder.trading_cost.wide_threshold_label": "Wide, above 1.5%",
    "compounder.trading_cost.hover_both": "recorded {recorded}% ({time}) · 10-day avg {estimated}% · gap {gap}pt",
    "compounder.trading_cost.hover_recorded_only": "recorded {recorded}% ({time})",
    "compounder.trading_cost.hover_estimated_only": "10-day avg {estimated}%",
    "compounder.trading_cost.chart_description": (
        "The bright filled line is the 10-trading-day rolling average "
        "of the daily estimated spread, from price alone - smoother "
        "than any single day, which the Corwin-Schultz estimator can "
        "genuinely report as 0% on a day it detected no real spread "
        "signal (a real reading, never a gap it failed to fill). "
        "Solid bright dots with a dark ring are real recorded spreads, "
        "always drawn on top of the line. The soft tinted zone marks "
        "the period since recording began — a day inside it with no "
        "dot simply wasn't sampled that day (rejected, a holiday, or "
        "a miss), never filled in with an estimate standing in for a "
        "real quote. The dashed line marks the wide-spread threshold."
    ),
    "compounder.trading_cost.chart_zero_note": (
        "A 0% day means the estimator detected no spread signal that "
        "day — not a missing reading."
    ),

    # Section 5 — day-by-day table (structure unchanged).
    "compounder.trading_cost.table_title": "Day by day",
    "compounder.trading_cost.table_col_date": "Date",
    "compounder.trading_cost.table_col_close": "Close",
    "compounder.trading_cost.table_col_recorded_bid": "Recorded bid",
    "compounder.trading_cost.table_col_recorded_ask": "Recorded ask",
    "compounder.trading_cost.table_col_recorded_spread": "Recorded spread %",
    "compounder.trading_cost.table_col_estimated_spread": "Estimated spread %",
    "compounder.trading_cost.footnote": (
        "Estimated spreads use the Corwin & Schultz (2012) high-low "
        "method and are approximate, not a real quote. Recorded spreads "
        "(dots) are real mid-session bid/ask quotes, sampled once a day "
        "— never an after-hours snapshot. Neither figure includes "
        "brokerage fees, market impact on a larger order, or off-market "
        "trades."
    ),
    "compounder.trading_cost.no_price_data": (
        "No price history available for {ticker} right now."
    ),
    "compounder.trading_cost.not_in_roster_note": (
        "This stock isn't in the daily bid/ask recording set — figures "
        "here are model estimates from its daily prices."
    ),
    # Shares Outstanding by Year chart (TASK 102 Part B review fixes,
    # 18 Dec 2026, Director-directed) - Earnings Trends tab, live pages
    # only (no column mapping exists yet for the uploaded-workbook
    # equivalent - see that chart's own docstring).
    "compounder.earnings_trends.shares_outstanding_title": "Shares Outstanding by Year",
    "compounder.earnings_trends.shares_outstanding_yaxis": "Shares",
    "compounder.earnings_trends.shares_outstanding_dilution": "Dilution: {pct}% CAGR",
    "compounder.earnings_trends.shares_outstanding_buybacks": "Buybacks: {pct}% CAGR",
    "compounder.earnings_trends.shares_outstanding_flat": "Flat: ~0% CAGR",
    "compounder.earnings_trends.shares_outstanding_average": "Average {value}",
    "compounder.earnings_trends.shares_outstanding_large_change": (
        "Large change in share count, check for a merger, listing or "
        "capital raise"
    ),
    # Company description (17 Sep 2026), Deep Dive page only, Option A:
    # a one-liner under the title row (first sentence of the provider's
    # own business summary, truncated ~140 chars) that opens into a full
    # "About <name>" expander with the summary in full plus a facts row.
    # Every string here is short static UI chrome; the summary text
    # itself is the data provider's own copy, shown as published, never
    # translated or rewritten (see the provenance caption below).
    "dd.about.more": "more",
    "dd.about.heading": "About {name}",
    "dd.about.fact_sector": "Sector",
    "dd.about.fact_industry": "Industry",
    "dd.about.fact_employees": "Employees",
    "dd.about.fact_hq": "HQ",
    "dd.about.fact_website": "Website",
    "dd.about.provenance": (
        "Company's own profile via the data provider, shown as "
        "published (English) — not written or endorsed by this site."
    ),
    "dd.about.provenance_es_suffix": " (perfil en inglés, del proveedor de datos)",

    # SEO Commit E (18 Sep 2026, mocks/snapshot_faq_schema_mock.html): the
    # "Common questions" FAQ block on /s/<ticker> - every answer built
    # from the SAME stored scan row the rest of the page already renders,
    # never a second fetch (see snapshot_render.py's own comment at each
    # call site). "Value Score" translates to the site's own established
    # "Puntaje Value" term (matches dd.kpi.value_score and friends
    # elsewhere in this file); pub["valuation_label"] itself (e.g.
    # "Undervalued") stays untranslated either way, per this codebase's
    # standing rule for engine-output words (see snapshot_render.
    # _valuation_note()'s own docstring) - snapshot_render.py passes it
    # through unchanged regardless of which language string wraps it.
    # Commit J (21 Sep 2026, owner-reported): the "not currently trading"
    # banner for a ticker flagged "stale" by nightly_scan.analyze_ticker_
    # lite()'s ghost-price guard - see snapshot_render._not_trading_
    # banner()'s own docstring. {date} is the last day the price
    # GENUINELY changed (score_history.last_real_price_date()), not the
    # most recent scan date - a ghost-priced ticker is scanned (and
    # shows the same frozen price) every night.
    "snapshot.not_trading_banner": "Not currently trading — last price {date}. This ticker may be delisted, halted or merged; valuation figures are suppressed until it prices again.",
    "snapshot.not_trading_banner_no_date": "Not currently trading. This ticker may be delisted, halted or merged; valuation figures are suppressed until it prices again.",
    "snapshot.faq.heading": "Common questions",
    "snapshot.faq.disclaimer": "This is a described calculation from public data, not a recommendation.",
    "snapshot.faq.undervalued_q": "Is {ticker} undervalued?",
    "snapshot.faq.undervalued_a": (
        "As of {date}, {ticker} trades at {price} against a computed "
        "intrinsic value of {intrinsic} ({mos} margin of safety) - "
        "StocksDeepDive's valuation label for this is {valuation}."
    ),
    "snapshot.faq.value_score_q": "What is {company}'s Value Score?",
    "snapshot.faq.value_score_a": (
        "{company}'s Value Score is {score} as of {date} - it combines "
        "value, quality, crowd psychology and market attention into one number."
    ),
    "snapshot.faq.dividend_q": "Does {ticker} pay a dividend?",
    "snapshot.faq.dividend_a_with_yield": (
        "Yes - {ticker}'s trailing twelve-month dividend is {ttm}/share, "
        "a yield of {yield_pct}% at the current price (as of {date})."
    ),
    "snapshot.faq.dividend_a_no_yield": (
        "Yes - {ticker}'s trailing twelve-month dividend is {ttm}/share (as of {date})."
    ),
    "snapshot.faq.about_q": "What does {company} do?",
    "snapshot.faq.about_a": "{sentence} ({provenance})",
    "snapshot.faq.about_provenance": (
        "company's own profile via the data provider, shown as published "
        "(English) - not written or endorsed by this site"
    ),

    # Top 100 tab, Commit 2 (Sep 2026) - nav.top100 lives with the rest
    # of nav.* near the top of this dict; kept here instead purely to
    # keep this whole feature's EN copy in one place to review/edit.
    "nav.top100": "\U0001F3C6 Top 200",
    "nav.currency_risk": "\U0001F4B1 Currency Risk",
    # v2 amendment (Sep 2026): subtitle carries the task's own EXACT
    # disclosure sentence, shown both as the page's own top banner AND
    # (bolded, first) inside the methodology expander - "prominently"
    # per the task's own instruction, in both places rather than
    # picking one.
    "top100.subtitle": (
        "Qualitative scores and inversion scenarios are generated by "
        "Claude ({model}, {date}) - subjective analytical judgments shown "
        "for your evaluation; they never alter the site's own scores; "
        "described screening, not advice."
    ),
    # Commit 2 (2 Oct 2026, owner-directed): one muted caption directly
    # under the page title, so a reader opens the page already knowing
    # what #1 means before scanning the list - the ranking is by
    # business quality (Research Score), and price only enters through
    # each card's own Margin of Safety.
    "top100.ranking_caption": (
        "Ranked by business quality (Research Score). Price enters only "
        "through each card's Margin of safety - #1 is the strongest "
        "business, not the cheapest stock."
    ),
    "top100.methodology_heading": "Methodology",
    "top100.methodology_pipeline": (
        "**Two stages.** The numbers pick the 200; the analysis alone "
        "ranks them; price sorts, never scores. Selection and the "
        "Value Score are pure arithmetic over this site's own scanned "
        "fundamentals - no AI judgment anywhere near which 200 "
        "companies make the pool. Ranking WITHIN that pool (the "
        "Research Score, and which names surface in the Top 20 tabs) "
        "draws purely on Claude's qualitative analysis; price (margin "
        "of safety, Value Score) never enters that number - it's a "
        "sort option instead, see below."
    ),
    "top100.methodology_body": (
        "**Selection.** After the nightly scan, every saved public universe's "
        "scan rows are merged (the TradingView-CSV import queue is never "
        "included), de-duplicated by ticker keeping each ticker's highest "
        "Value Score, and the top 200 are kept.\n\n"
        "**AI scoring.** Each company is scored by Claude on ten analytical "
        "dimensions - AI exposure, competitive position, regulatory & legal, "
        "customer concentration, pricing power & cost pass-through, "
        "accounting quality, balance sheet & fixed charges, management "
        "quality, capital allocation, and reinvestment runway - each an "
        "integer 1-5 (5 is always the good outcome for a holder) plus a "
        "one-line justification naming its source period. A dimension the "
        "model has no confident public-record knowledge of is left blank "
        "(null), never guessed at a middle value; three or more blanks and "
        "the company is marked NOT RATED rather than scored. Claude also "
        "writes a one-sentence \"inversion\" - the single most plausible "
        "scenario that could seriously damage the company, plus a severity "
        "1-5 - purely descriptive, with zero effect on any score or "
        "ranking.\n\n"
        "**Research Score.** Computed in plain arithmetic, never by the "
        "model: the ten AI-scored dimensions alone, weighted as below, "
        "summed and rescaled onto a 0-100 feel so the number reads on the "
        "same scale as everything else on the page. Margin of safety "
        "contributes nothing to it - MOS already decides which companies "
        "enter the pool at all (via the Value Score), so folding it into "
        "the Research Score too would double-count valuation and let "
        "ordinary day-to-day price movement distort what's meant to be a "
        "pure read of the business. MOS stays on every row as information, "
        "and is its own sort option below (\"Best value today\").\n\n"
        "**Cache and cadence.** A score is cached per ticker, model and "
        "rubric version, and re-read whenever the company publishes new "
        "results - and at least every ~6 months even without one - or "
        "on demand via the owner's own \"refresh all\" button below; "
        "only newly-entered companies and those with new results to "
        "read are sent to the API on an ordinary night (capped at 120 "
        "a night). Scoring runs through Anthropic's Batch API, and to "
        "reduce cost, companies are assessed in small groups rather "
        "than one at a time - each company is still scored "
        "independently within its group."
    ),
    "top100.methodology_decircularisation": (
        "**Never double-counted.** This site separately computes a purely "
        "numeric Quality factor straight from public financial data - "
        "return on equity, net profit margin, return on invested capital, "
        "revenue growth, earnings growth, free cash flow, and the "
        "debt-to-equity ratio. Claude is explicitly instructed to add "
        "judgment that numeric pipeline cannot see, never to restate what "
        "it already measures: competitive position never re-scores "
        "absolute profitability (only the durability of an edge versus "
        "named peers); pricing power never re-scores today's margin "
        "(only the forward ability to defend it); balance sheet & fixed "
        "charges never re-scores the raw debt-to-equity ratio (only the "
        "maturity wall, coverage and fixed-cost rigidity); capital "
        "allocation never re-scores the current return-on-capital level "
        "(only incremental deployment decisions); reinvestment runway "
        "never re-scores the recent growth rate (only how much runway "
        "remains going forward)."
    ),
    "top100.methodology_headwind": (
        "**Headwind vs inversion.** Two different questions, easy to "
        "confuse: the inversion is hypothetical - the single most "
        "plausible scenario that COULD seriously damage the company. "
        "The current headwind is present and factual - the actual, "
        "standing reason the market is discounting the stock right now "
        "(demand, margins, competition, regulation, sentiment), as at "
        "the analysis date shown on the line itself. Refreshed when the "
        "company publishes new results - and at least every ~6 months "
        "- with the rest of the score, never on a live feed; \"no "
        "clearly identifiable headwind\" is a permitted, honest answer "
        "and simply shows no line."
    ),
    "top100.headwind_label": "Current headwind:",
    "top100.headwind_date_caption": "read {date}",
    "top100.methodology_weights_heading": "Research Score weights (out of 100)",
    "top100.sort_heading": "Sort views",
    "top100.sort_label": "Rank by:",
    "top100.sort_option_research": "Research Score",
    "top100.sort_option_value_today": "Best value today",
    "top100.sort_option_value_score": "Value Score",
    "top100.sort_option_severity": "Inversion severity",
    "top100.sort_caption_research": "Claude's ten-dimension analytical read, highest first.",
    "top100.sort_caption_value_today": "companies rated 70+ only, cheapest first",
    "top100.sort_caption_value_score": "the site's own numeric ordering, unchanged.",
    "top100.sort_caption_severity": "worst plausible scenarios first.",
    "top100.col_severity": "Inversion severity",
    "top100.methodology_au_extension": (
        "**Top 20 · Australia** always fields a full twenty: when the global "
        "200 alone has fewer than 20 Australians, the next-best ASX "
        "companies by Value Score are added as an \"ASX extension\" and "
        "scored identically - they appear ONLY on that tab, and never "
        "affect the Full 200, Top 20 · Mixed, Top 20 · USA, or any other "
        "list on this site."
    ),
    "top100.no_data": "No Top 200 selection has run yet - check back after the next nightly scan.",
    "top100.currency_banner": (
        "{count} of these {total} companies are priced in USD. Over 5 years, "
        "currency movement can matter more to an AUD return than which stock "
        "was picked - that's a position-sizing question, not a quality one, "
        "and it is never part of the Research Score above. "
        "[\U0001F4B1 See how much currency risk that carries →](/currency-risk)"
    ),
    "top100.changes_heading": "What changed since the last selection",
    "top100.changes_none": "No changes since the last selection.",
    # TASK 99c (Director/owner-directed, 12 Dec 2026): the unified
    # changes-box selector's own "Top 200" option label/title suffix -
    # no existing tab is literally labeled this (closest is tab_full,
    # "Full 200") so it gets its own dedicated key rather than reusing
    # a mismatched one.
    "top100.changes_option_top200": "Top 200",
    # The Rising Stars option's own "not enough history yet" caption -
    # told apart from "2 runs, genuinely no diff" (both would otherwise
    # share top100.changes_none's generic wording).
    "top100.changes_rs_awaiting_second_run": "Changes show after the second nightly run.",
    # Top 100 Commit 5 (25 Sep 2026, owner-reported, industry mock): the
    # compact 3-row changes strip, replacing the old bullet-list keys
    # (changes_new/changes_dropped/changes_would_rank, removed - their
    # only caller, top100_render._changes_strip(), no longer exists in
    # that shape).
    "top100.changes_strip_new_label": "▲ New ({n})",
    "top100.changes_strip_dropped_label": "▼ Dropped ({n})",
    "top100.changes_strip_awaiting_label": "⏳ Awaiting first score ({n})",
    # TASK 81 (Director-directed, owner-approved, 28 Nov 2026): a
    # genuinely NOT RATED ticker (the model already scored it and
    # declined - >= NOT_RATED_MIN_NULLS null dimensions) used to be
    # wrongly lumped into the "Awaiting first score" row above (which
    # _shelf_row_html() itself never does, showing it correctly as
    # NOT RATED) - split into its own grey row here.
    "top100.changes_strip_not_rated_label": "◇ Not rated ({n})",
    # TASK 83 (Director-directed, 28 Nov 2026, CIG case): now carries
    # {score}/{cutoff} placeholders (top100_engine.pool_changes()'s own
    # "below_cutoff" reason_kind) - the literal "200" is kept in the
    # static text itself (not a placeholder) so a plain
    # i18n.t(..., lang) call with no format args (e.g. test_pool_
    # expansion_v200.py's own "Top 200" wording check) still reads it.
    "top100.changes_strip_reason_cutoff": (
        "Value Score {score} — below tonight's top 200 cut-off of {cutoff}"
    ),
    # TASK 89 (Director-directed, Director-verified, 2 Dec 2026): the
    # new-chip mirror of changes_strip_reason_cutoff above - same
    # {score}/{cutoff} placeholders, plus {gap} (value_score - cutoff,
    # always shown with its sign).
    "top100.changes_strip_reason_new": (
        "Value Score {score} — above tonight's cut-off of {cutoff} ({gap})"
    ),
    # Fallback for a "new" ticker pool_changes() has no value_score/
    # cutoff for (e.g. a test fixture or an older row from before
    # TASK 83 added those fields) - no numbers, never a fabricated gap.
    "top100.changes_strip_reason_new_unknown": "Entered the Top 200 tonight",
    # Fallback for a dropped ticker pool_changes() knows is still
    # scanned and not excluded by a known rule, but has no diagnostic
    # score/cutoff data to name a number for (e.g. no selection_diag
    # has ever been saved) - the OLD generic wording, kept as its own
    # key rather than reused so the two can read differently if a
    # future task wants that.
    "top100.changes_strip_reason_cutoff_unknown": (
        "still scanned, but its Value Score fell outside the top 200"
    ),
    "top100.changes_strip_reason_excluded": "excluded by: {rule}",
    "top100.changes_strip_reason_delisted": "no longer appears in any scanned universe",
    "top100.exclude_rule_stale": "not currently trading",
    "top100.exclude_rule_dcf_unreliable": "unreliable DCF valuation",
    "top100.exclude_rule_fund": "fund or investment trust",
    "top100.exclude_rule_fallback_financials": "fallback financials data",
    "top100.exclude_rule_dedupe": "duplicate listing of another ticker already in the pool",
    "top100.changes_strip_awaiting_tooltip": (
        "would rank in the top 20 by Value Score — scored once it has "
        "held a pool slot for {n} consecutive nights"
    ),
    "top100.changes_strip_caption": (
        "hover for reasons · newcomers are scored once they've held a "
        "pool slot for {n} consecutive nights · dropped companies keep "
        "their cached scores until their next results."
    ),
    "top100.tab_mixed": "Top 20 · Mixed",
    "top100.tab_au": "Top 20 · Australia",
    "top100.tab_us": "Top 20 · USA",
    # TASK 24 (Director-directed, 29 Oct 2026, test stage behind
    # TOP20_FOREIGN_TAB_LIVE): placed right after "Top 20 · USA" by
    # render_top100_page() itself - see that function's own comment.
    "top100.tab_us_foreign": "Top 20 · Foreign US-listed",
    "top100.tab_full": "Full 200",
    # TASK 48 part B (Director-directed, 12 Nov 2026): the "Near the
    # cut-off" tab, placed right after "Full 200".
    "top100.tab_near_cutoff": "Near the cut-off",
    "top100.near_cutoff_empty": "No companies within 2 points of the cut-off today.",
    "top100.near_cutoff_gap_chip": "-{gap} below cut-off",
    # TASK 83 item 4 (Director-directed, 28 Nov 2026, CIG case): the
    # compact-row label for a near-cut-off candidate with no rated
    # score_row - never scored at all, or NOT RATED (_render_near_
    # cutoff_tab()'s own replacement for silently skipping these).
    "top100.near_cutoff_compact_not_rated": "not yet rated",
    # TASK 85 (Director-directed, 1 Dec 2026) - "Risk vs reward" tab:
    # x = Business Risk (0-100), y = % upside to intrinsic value, a
    # diagonal hurdle line. Owner-only until TOP200_RISK_REWARD_LIVE
    # is on (top100_engine.top200_risk_reward_live()).
    "top100.tab_risk_reward": "Risk vs reward",
    "top100.risk_reward_slope_label": "Hurdle line slope (required upside per point of risk)",
    # TASK 86 (Director-directed, 1 Dec 2026) - hurdle floor, ranked
    # table, jitter, holdings/watchlist, headwind, filters, labels.
    "top100.risk_reward_floor_label": "Minimum upside (%, the hurdle's flat floor)",
    "top100.risk_reward_market_filter_label": "Market",
    "top100.risk_reward_sector_filter_label": "Sector",
    "top100.risk_reward_highlight_label": "Highlight my holdings and watchlist",
    "top100.risk_reward_show_all_tickers_label": "Show all tickers",
    "top100.risk_reward_tag_holding": "Holding",
    "top100.risk_reward_tag_watchlist": "Watchlist",
    "top100.risk_reward_headwind_label": "Headwind",
    "top100.risk_reward_legend_member": "My holdings/watchlist",
    "top100.risk_reward_table_heading": "Ranked by upside above hurdle",
    "top100.risk_reward_table_more": "{n} more",
    "top100.risk_reward_col_rank": "Rank",
    "top100.risk_reward_col_membership": "Tag",
    "top100.risk_reward_col_upside": "Upside %",
    "top100.risk_reward_col_hurdle": "Hurdle %",
    "top100.risk_reward_col_above_by": "Above by (pts)",
    "top100.risk_reward_x_axis_short": "Risk",
    "top100.risk_reward_tile_above": "Above the line",
    "top100.risk_reward_tile_below": "Below the line",
    "top100.risk_reward_tile_not_plotted": "Not plotted",
    "top100.risk_reward_empty": "No companies could be plotted today.",
    "top100.risk_reward_description": (
        "Scatter chart: each dot is a Top 200 company. The x-axis is "
        "Business Risk (0-100, higher is riskier), built from a "
        "weighted blend of several of Claude's existing 1-5 ratings. "
        "The y-axis is percent upside to intrinsic value. A dashed "
        "diagonal hurdle line marks the required upside for a given "
        "risk level; a green circle on or above the line has enough "
        "upside for its risk, a red triangle below it does not. "
        "Companies above 200% upside are drawn at that cap, marked "
        "with a white outline, so one extreme outlier can't squash "
        "the rest of the chart."
    ),
    "top100.risk_reward_excluded_heading": "Not plotted ({n})",
    "top100.risk_reward_x_axis": "Business Risk (0-100, higher = riskier)",
    "top100.risk_reward_y_axis": "% upside to intrinsic value",
    "top100.risk_reward_legend_above": "Above hurdle (OK)",
    "top100.risk_reward_legend_below": "Below hurdle (not enough upside for the risk)",
    "top100.risk_reward_hurdle_label": "Hurdle line",
    "top100.risk_reward_reason_missing_data": "missing price or intrinsic value",
    "top100.risk_reward_reason_dcf_unreliable": "DCF-unreliable valuation",
    "top100.risk_reward_reason_not_scored": "no rating yet",
    "top100.risk_reward_reason_not_rated": "Not rated (no dimension scores)",
    "top100.risk_reward_capped_suffix": "(actual {pct}%, shown capped at 200%)",
    # TASK 90 (Director-directed, owner-approved 3 Dec 2026) - "Top 20
    # Rising Stars" tab: fast-growing companies with real unit
    # economics whose current FCF/profit is depressed by growth
    # spending. Owner-only until TOP200_RISING_STARS_LIVE is on
    # (rising_stars_engine.top200_rising_stars_live()).
    "top100.tab_rising_stars": "Top 20 Rising Stars",
    # TASK 108C (Director-directed, 24 Dec 2026): the new tab inside
    # the Top 200 page, right after Rising Stars.
    "top100.tab_temporary_setback": "Temporary setback",
    "top100.rising_stars_caption": (
        "Growth companies - higher risk than the Top 200. Not a recommendation."
    ),
    "top100.rising_stars_building": "Building - first list after tonight's run.",
    # TASK 90f (10 Dec 2026): the saved run's own run_night, shown
    # above the table so it's clear this is last night's result, not
    # a live recompute - see top100_render._render_rising_stars_tab_
    # inner()'s own docstring.
    "top100.rising_stars_run_date": "As of {date}.",
    "top100.rising_stars_unavailable": "Rising Stars temporarily unavailable.",
    "top100.rising_stars_score_col": "Rising Stars Score",
    "top100.rising_stars_col_revenue_growth": "Revenue growth",
    "top100.rising_stars_col_gross_margin": "Gross margin",
    "top100.rising_stars_col_owner_earnings": "Owner earnings before growth",
    "top100.rising_stars_col_op_margin": "Op margin now vs 2y ago",
    "top100.rising_stars_col_runway": "Runway",
    # TASK 104 (18 Dec 2026): Incremental Operating Margin - how much
    # of each extra dollar of sales became extra operating profit.
    "top100.rising_stars_col_iom": "Incremental op margin",
    "top100.rising_stars_col_dilution": "Dilution %/yr",
    "top100.rising_stars_runway_fcf_plus": "FCF+",
    "top100.rising_stars_funnel_expander": "Gate funnel",
    "top100.rising_stars_funnel_heading": "Gate",
    "top100.rising_stars_no_data_heading": "No data, by gate",
    "top100.rising_stars_no_no_data": "None.",
    "top100.rising_stars_no_data_label": "no data",
    "top100.rising_stars_awaiting_cap": "Awaiting statements (cap): {n}",
    "top100.rising_stars_near_misses_heading": "Near misses (failed exactly one gate)",
    "top100.rising_stars_no_near_misses": "None.",
    "top100.rising_stars_gate_revenue_growth": "Revenue growth",
    "top100.rising_stars_gate_gross_margin": "Gross margin",
    "top100.rising_stars_gate_owner_earnings": "Owner earnings before growth",
    "top100.rising_stars_gate_capex_scaling": "Capex scaling",
    "top100.rising_stars_gate_op_margin": "Operating margin improvement",
    "top100.rising_stars_gate_cash_runway": "Cash runway",
    "top100.rising_stars_gate_dilution": "Dilution",
    "top100.rising_stars_gate_no_data": "No data",
    "top100.rising_stars_not_yet_scored_heading": "Not yet scored",
    "top100.rising_stars_not_yet_scored_caption": (
        "These companies passed every Rising Stars gate but haven't been "
        "rated by our AI model yet."
    ),
    "top100.rising_stars_scoring_pending": "Scoring pending",
    "top100.rising_stars_days_in_list": "{days} day(s) in list",
    "top100.col_ticker": "Ticker",
    "top100.col_company": "Company",
    "top100.col_reason": "Reason",
    "top100.col_price": "Price",
    "top100.col_intrinsic_value": "Intrinsic Value",
    # TASK 50 (Director-directed, 12 Nov 2026): owner-only Excel export
    # button, one per Top 200 tab.
    "top100.export_button": "Download (Excel)",
    # TASK 42 item 6b (Director-directed): the "good company, fallen a
    # long way" tab.
    "top100.tab_quality_on_sale": "Quality on sale",
    # TASK 44 item 9 (Director-approved): reveals every candidate past
    # the first 20 shown by default.
    "top100.quality_on_sale_show_all_button": "Show all ({count})",
    # Director's TASK 7, final version (14 Oct 2026): one "Top 20" tab
    # per new market in the pool, after "Top 20 · USA" - see top100_
    # render._new_market_tab_plan()'s own docstring for which markets
    # get a tab. "country_europe" is the fixed label for the one
    # grouped continental-Europe tab (top100_render._EUROPE_COUNTRIES);
    # the others are real peer_context.market_for() return values.
    "top100.tab_market": "Top 20 · {country}",
    "top100.country_canada": "Canada",
    "top100.country_united_kingdom": "United Kingdom",
    "top100.country_japan": "Japan",
    "top100.country_europe": "Europe",
    # The individual continental-European country names (rule 2a's
    # per-row country badge on the ONE grouped "Top 20 · Europe" tab
    # names the row's own country, e.g. "France" - never the group
    # label "Europe" itself).
    "top100.country_france": "France",
    "top100.country_germany": "Germany",
    "top100.country_netherlands": "Netherlands",
    "top100.country_switzerland": "Switzerland",
    "top100.country_sweden": "Sweden",
    # TASK 93 (Director-directed, 4 Dec 2026): Oslo All Share - Norway
    # joins the continental-Europe grouping (top100_render._EUROPE_
    # COUNTRIES), same "same treatment as OMX Stockholm 30 everywhere"
    # instruction this task gave for Sweden's own equivalent entry
    # just above - this key backs the per-country line inside that
    # collapsed "Europe" bucket, not a standalone tab.
    "top100.country_norway": "Norway",
    # Rule 6's plain count line, demonym form when known (Canada/
    # United Kingdom/Japan/Europe today); market_count_line_generic is
    # the fallback for any future market without one yet on file.
    "top100.demonym_canada": "Canadian",
    "top100.demonym_united_kingdom": "British",
    "top100.demonym_japan": "Japanese",
    "top100.demonym_europe": "European",
    "top100.market_count_line": "{count} {demonym} companies are in this week's Top 200.",
    "top100.market_count_line_generic": "{count} companies from {country} are in this week's Top 200.",
    "top100.empty_tab": "Nothing to show here yet.",
    "top100.col_value_score": "Value Score",
    "top100.col_mos": "MOS",
    "top100.col_research_score": "Research Score",
    "top100.col_your_score": "This company's score",
    # Dividend yield display (26 Sep 2026, owner-approved mock) -
    # display-only, same "carried through, never scored" status as
    # psychology/sector - see top100_engine.select_top100_pool()'s own
    # comment.
    "top100.div_prefix": "Div",
    "top100.no_div": "no div",
    "top100.dividend_yield_label": "Dividend yield",
    # RUBRIC_VERSION v4 (26 Sep 2026, owner-approved mock, "top100_v4_
    # market_structure_onefoot_mock.html") - display-only, same
    # "carried through, never scored" status as every other Top 100
    # display field.
    "top100.market_structure_label": "Market structure",
    "top100.easy_decision_label": "Easy decision?",
    "top100.structure_monopoly": "MONOPOLY",
    "top100.structure_duopoly": "DUOPOLY",
    "top100.structure_oligopoly": "OLIGOPOLY",
    "top100.structure_competitive": "COMPETITIVE",
    "top100.one_foot_yes_chip": "✓ ONE-FOOT HURDLE",
    "top100.one_foot_no_chip": "✗ HIGH BAR",
    # RUBRIC_VERSION v5 (30 Sep 2026, owner-approved mock, "mock_top100_
    # v5_munger_line.html") - display-only, same "carried through,
    # never scored" status as every other Top 100 display field.
    "top100.business_quality_label": "Business quality:",
    "top100.big_wave_label": "Big wave to ride:",
    "top100.munger_yes_chip": "◆ MUNGER-QUALITY",
    "top100.munger_no_chip": "◇ NOT MUNGER-QUALITY",
    "top100.big_wave_tailwind_chip": "🌊 BIG WAVE",
    "top100.big_wave_flat_chip": "〰 FLAT WATER",
    "top100.big_wave_headwind_chip": "⛔ AGAINST THE TIDE",
    "top100.methodology_munger_wave": (
        "**Business quality vs big wave.** Two more descriptive verdicts, "
        "both display-only with zero effect on ranking. The business-"
        "quality verdict (Munger-quality or not) is judged on the "
        "BUSINESS itself, never on today's price. The big-wave verdict "
        "(tailwind, flat, or headwind) is judged on the company's "
        "MARKET, never on the company's own execution or share of it."
    ),
    # Top 100 filter row (render-only, zero Opus cost, owner-approved
    # mock "mock_top100_filters.html", 1 Oct 2026) - four independent
    # segmented-control filters on the four verdicts above. Field
    # labels are their own short phrasing (not a byte-for-byte reuse of
    # business_quality_label/big_wave_label above, which carry a
    # trailing colon meant for the card's own verdict line, not a
    # filter widget); easy_decision_label/market_structure_label ARE
    # reused as-is since those two already read correctly as a filter
    # label with no change. Option vocabulary (All/Yes/No/Tailwind/
    # Flat/Headwind) is its own small, reusable set, deliberately
    # plainer than the decorated card chips (◆ MUNGER-QUALITY etc.) -
    # a filter's own options read better unadorned; market structure's
    # options reuse structure_monopoly/duopoly/oligopoly/competitive
    # above verbatim, the one dimension where the chip text already is
    # a single plain word.
    "top100.filter_heading": "Filter",
    "top100.filter_munger_label": "Business quality (Munger)",
    "top100.filter_wave_label": "Big wave to ride",
    "top100.filter_option_all": "All",
    "top100.filter_option_yes": "Yes",
    "top100.filter_option_no": "No",
    "top100.filter_option_tailwind": "Tailwind",
    "top100.filter_option_flat": "Flat",
    "top100.filter_option_headwind": "Headwind",
    "top100.filter_result_all": "Showing **{n} of {total}** companies",
    "top100.filter_result_active": (
        "Showing **{n} of {total}** companies · rank numbers kept from the full list"
    ),
    "top100.filter_no_matches": "No companies match these filters.",
    "top100.filter_clear_button": "Clear filters",
    "top100.methodology_filters": (
        "**Filters.** The filter row uses the same verdicts already "
        "shown on each card above - it only hides or shows rows "
        "already on the page, never changes a rank or a score."
    ),
    # DCF-unreliable pool exclusion (1 Oct 2026, owner-directed, Part B
    # finding): companies whose model intrinsic value lands implausibly
    # far above the price are excluded from selection entirely (see
    # top100_engine._is_dcf_unreliable()'s own docstring) - this
    # sentence names that rule for a reader who notices a company is
    # simply absent, never wondering if it was silently demoted.
    "top100.methodology_dcf_unreliable": (
        "**DCF-unreliable exclusion.** A company whose model value "
        "comes out more than 3x its current price is treated as a "
        "data artefact, not a real discount, and is excluded from the "
        "Top 200 pool entirely - it never costs a scoring call or "
        "occupies a slot another company could have filled."
    ),
    # Same pool-exclusion rule's defensive chip (top100_render._dcf_
    # unreliable_chip_html()) - should never actually render once the
    # exclusion above is live, but covers a pool row saved by an older
    # nightly run before this fix existed.
    "top100.dcf_unreliable_chip": "DCF unreliable",
    "top100.dcf_unreliable_tooltip": (
        "Model value more than 3× the price — treated as a data "
        "artefact, not a discount."
    ),
    # TASK 37 (Director-directed, 6 Nov 2026, ADBE case): a row
    # admitted to the Top 200 by the high-quality exception to the 3x
    # DCF-unreliable exclusion keeps its "DCF unreliable" warning
    # visible (above) AND shows this extra chip, so a reader never
    # mistakes it for a clean valuation.
    "top100.quality_exception_chip": "Admitted: high quality + moat (valuation > 3x price)",
    # TASK 36 (Director-directed, owner-reported, 6 Nov 2026): the
    # weekly-pivot-low support-levels chip - a port of the owner's own
    # TradingView levels (ta.pivotlow(3,3), broken only after two
    # consecutive weekly closes below). {month_year}/{price} are
    # pre-formatted strings (top100_render.py's own month-abbreviation
    # map and currency_symbol-prefixed price string - no further
    # i18n.t() formatting needed on them); {pct_above}/{drop} are
    # plain numbers, formatted inline below with their own sign/
    # percent symbol.
    "top100.support_chip": "Support {month_year} · {price} · +{pct_above}% above",
    # TASK 52 (Director-directed, 12 Nov 2026, PGHN.SW owner-reported):
    # the same chip, with the "5y+ low" flag inserted between the price
    # and the "+X% above" figure - support_levels_engine.compute_
    # support_levels() only ever sees 5 years of history, so a floor
    # first set earlier than that shows its most recent touch date
    # instead; this flag says "likely older/deeper than the date shown"
    # whenever the chosen support sits within 1% of the lowest weekly
    # low anywhere in that 5-year window.
    "top100.support_chip_5y_low": "Support {month_year} · {price} · {flag} · +{pct_above}% above",
    "top100.support_5y_low_flag": "5y+ low",
    "top100.no_support_chip": "No support below - lowest since {month_year}",
    "top100.support_drop_suffix": " · {drop}% from 12-month high",
    # TASK 39 (Director-directed): "−52% from Aug 2023 peak (3y high)".
    "top100.drop_chip": "{drop}% from {month_year} peak (3y high)",
    "top100.drop_tooltip": (
        "Highest weekly close in the last 3 years.\n"
        "Peak {peak_price} ({peak_date}) · current {price} · {drop}% off that peak"
    ),
    # TASK 44 item 10 (Director-directed, 11 Nov 2026): cross-list
    # chips - shown on row 3 right after the drop chip.
    "top100.cross_list_also_on_sale_chip": "★ Also on Quality on sale · #{rank}",
    # TASK 59 (Director-directed, 14 Nov 2026): "overall" added so this
    # global Value Score rank (from _global_value_score_ranks(), the
    # SAME number the "TOP 200 · #<n>" origin badge already shows) is
    # never mistaken for the tab's own 1-20 position number the card
    # sits at - the two are unrelated numbering schemes shown right
    # next to each other on a Quality on sale card.
    "top100.cross_list_also_in_top200_chip": "★ Also in Top 200 · #{rank} overall",
    "top100.support_tooltip": (
        "Weekly pivot low (3,3), unbroken (2-close rule) - same logic "
        "as your TradingView levels.\n"
        "Price {price} · support {support} (week of {support_date}) · "
        "next support below: {next_support}\n"
        "Check your chart for the authority."
    ),
    "top100.no_support_tooltip": (
        "Weekly pivot low (3,3), unbroken (2-close rule) - same logic "
        "as your TradingView levels.\n"
        "Price {price} · no confirmed pivot low survives below it - "
        "lowest weekly close since {lowest_since_date}: {lowest_since}\n"
        "Check your chart for the authority."
    ),
    # TASK B (MOS% display rule): shown by display_mos_pct() (snapshot_
    # store.py) in place of a margin-of-safety percentage, at every
    # human-facing site, whenever the row's dcf_unreliable_symmetric
    # (or dcf_unreliable) flag is True. Not namespaced to top100 - this
    # is the one shared string every MOS% site uses.
    "mos.model_unreliable": "Model unreliable",
    "top100.previous_rubric_chip": "previous rubric",
    # Top 100 selection freshness fix (30 Sep 2026, owner-directed): a
    # small muted chip next to Value Score when the row's chosen scan
    # is older than POOL_MAX_FULL_SCAN_AGE_DAYS (top100_engine.py) with
    # no fresher candidate available - never hides the row, purely a
    # freshness disclosure.
    "top100.stale_valuation_chip": "valuation {n} days old",
    # Selection-rule change (same fix): the first night after this
    # deploy, the changes strip's own New/Dropped/Awaiting diff would be
    # comparing pools chosen under two DIFFERENT selection rules (an
    # artificial, meaningless diff) - shown instead of the usual strip
    # for exactly one night.
    "top100.changes_strip_rule_changed": "selection rule changed — comparison resumes tomorrow",
    "top100.shelf_heading": "Awaiting score / not rated",
    "top100.shelf_chip_awaiting": "⏳ AWAITING",
    "top100.shelf_caption_awaiting": "scored once it has held a pool slot for {n} consecutive nights",
    # TASK 80 (Director-directed, owner-approved, 27 Nov 2026) - 3 real
    # AWAITING reasons replacing the one generic shelf_caption_awaiting
    # line above at its own call site (that key's text itself is
    # unchanged, still covered by tests/test_director_taskC_newcomer_
    # persistence_wording.py - see top100_render._shelf_row_html()'s
    # own docstring for exactly which of these 3 applies when).
    "top100.shelf_caption_awaiting_newcomer": "scored after {total} nights in the pool (night {n} of {total})",
    "top100.shelf_caption_awaiting_queued": "queued for tonight's scoring run",
    "top100.shelf_caption_awaiting_delayed": "scoring delayed - last run failed ({date})",
    # Audit fixes, Commit 1 (30 Sep 2026, owner-directed): a ticker that
    # has hit TOP100_FAILURE_MAX_ATTEMPTS scoring failures under the
    # current rubric stops being resubmitted - this caption replaces
    # the generic "scored automatically..." one so the AWAITING chip
    # never overpromises a retry that won't happen until the next
    # rubric bump.
    "top100.shelf_caption_scoring_failed": "scoring failed — will retry after the next rubric change",
    "top100.shelf_chip_not_rated": "◇ NOT RATED",
    "top100.shelf_caption_not_rated": "Not enough public information for an analytical score.",
    "top100.shelf_caption_degenerate_x2": "(the model returned a blank template twice; accepted as NOT RATED)",
    # COMMIT 3 of instruction_top200_unrated_and_blank_replies_combined.md
    # (5 Oct 2026, Director-directed, switch TOP200_BACKFILL_LIVE) - the
    # public "Not rated" section's own strings, exact wording from the
    # instruction. "the model" (not "the rating model") to match this
    # page's own existing name for it (see shelf_caption_degenerate_x2
    # and the methodology copy above) - the task's own "use that name
    # in place of 'the rating model'" instruction.
    "top100.not_rated_section_heading": "Not rated",
    "top100.not_rated_section_caption": (
        "These companies ranked high enough on the numbers to be considered for the "
        "Top 200 but have no rating. They are not part of the ranking above."
    ),
    "top100.not_rated_group_model_heading": "Not enough information to rate",
    "top100.not_rated_group_model_caption": (
        "The model judged that it did not know the company well enough to rate it."
    ),
    "top100.not_rated_group_failed_heading": "Could not be rated",
    "top100.not_rated_group_failed_caption": "Rating was attempted and failed. It will be tried again later.",
    "top100.origin_pool_badge": "🌐 TOP 200 · #{rank}",
    "top100.origin_pool_tooltip": "In the global Top 200 by Value Score — global rank #{rank}.",
    "top100.origin_extension_badge": "＋ ASX EXTENSION",
    "top100.origin_extension_tooltip": (
        "Outside the global Top 200 — added from the ASX scans so Australia "
        "always fields a full twenty; scored identically."
    ),
    # Top 100 Commit 3 (27 Sep 2026, owner-reported): share-class dedupe
    # (top100_engine.SHARE_CLASS_PAIRS/_dedupe_share_classes()) - the
    # other ticker of a pair like GOOG/GOOGL this row's own ticker won
    # on average traded volume.
    "top100.also_trades_as_chip": "also trades as {ticker}",
    # TASK 30 (Director-directed, 4 Nov 2026, Part A1): shown on any
    # Top 200 card whose current continuous run in the pool started
    # within the last 7 calendar days - {date} is a plain "4 Nov"-
    # style day+month, no year (never strftime/locale.setlocale()).
    "top100.recent_added_chip": "Recently added · {date}",
    "top100.why_here_label": "full dimension detail",
    "top100.tradability_chip": "⚠ wide spread · {pct}% - costly to trade",
    "top100.sentiment_fearful": "Fearful",
    "top100.sentiment_neutral": "Neutral",
    "top100.sentiment_greedy": "Greedy",
    "top100.inversion_line": "⚠ Inversion: {scenario} — severity {severity}/5",
    "top100.refresh_all_button": "🔄 Refresh all (owner)",
    "top100.refresh_all_running": "Submitting a fresh Batch API scoring run for every pooled company...",
    "top100.refresh_all_submitted": (
        "Refresh submitted - batch {batch_id} is now scoring every pooled "
        "company under the current rubric."
    ),
    "top100.refresh_all_nothing": "Nothing to refresh - the pool is empty (no scan data yet).",
    "top100.dim_ai_exposure": "AI exposure",
    "top100.dim_competitive_position": "Competitive position",
    "top100.dim_regulatory_legal": "Regulatory & legal",
    "top100.dim_customer_concentration": "Customer concentration",
    "top100.dim_pricing_power": "Pricing power & cost pass-through",
    "top100.dim_accounting_quality": "Accounting quality",
    "top100.dim_balance_sheet_fixed_charges": "Balance sheet & fixed charges",
    "top100.dim_management": "Management quality",
    "top100.dim_capital_allocation": "Capital allocation",
    "top100.dim_reinvestment_runway": "Reinvestment runway",
    # Hover-tooltip anchor text (task's own "the score's anchor
    # meaning") - concise restatements of top100_engine._SYSTEM_
    # PROMPT's own full anchors, one line each, for the chip title=
    # attribute and the tap-expand detail.
    "top100.dim_anchor_ai_exposure": "5 = immune to or a beneficiary of AI; 1 = directly substitutable by an AI tool",
    "top100.dim_anchor_competitive_position": "5 = structurally more profitable than named peers for a durable reason; 1 = undifferentiated among stronger rivals",
    "top100.dim_anchor_regulatory_legal": "5 = regulation compels purchase of the product; 1 = existential political/procurement risk or major litigation overhang",
    "top100.dim_anchor_customer_concentration": "5 = thousands of small customers; 1 = one customer is more than ~30% of revenue",
    "top100.dim_anchor_pricing_power": "5 = repeatedly raises prices above inflation without losing volume; 1 = a pure price-taker",
    "top100.dim_anchor_accounting_quality": "5 = cash conversion 80-120% of net income with minimal cost capitalisation; 1 = aggressive capitalisation materially inflates reported FCF",
    "top100.dim_anchor_balance_sheet_fixed_charges": "5 = net cash with a flexible cost base; 1 = leveraged with a near-term debt wall or heavy fixed costs",
    "top100.dim_anchor_management": "5 = a long record of doing what they said; 1 = a credibility problem (null freely if not publicly known)",
    "top100.dim_anchor_capital_allocation": "5 = a disciplined, accretive incremental-ROIC record; 1 = repeated value-destroying impairments",
    "top100.dim_anchor_reinvestment_runway": "5 = a long runway to redeploy capital at current high returns; 1 = dominant with nowhere left to put the money",

    # -----------------------------------------------------------------
    # Currency Risk page (25 Sep 2026, owner-approved mock, "headwind_
    # and_currency_risk_mock.html", section ②) - pure Python, no AI
    # calls, $0 ongoing beyond one cached-daily yfinance history call.
    # -----------------------------------------------------------------
    "currency_risk.page_title": "\U0001F4B1 Currency Risk",
    "currency_risk.subtitle": "How much your currency, not your stocks, can move an unhedged position.",
    "currency_risk.disclaimer": (
        "Described data, computed fresh from cached daily exchange-rate history - not "
        "advice, and not a forecast. Mean reversion is a tendency, not a promise."
    ),
    "currency_risk.base_label": "From",
    "currency_risk.quote_label": "To",
    "currency_risk.range_label": "Range:",
    "currency_risk.range_5y": "5y",
    "currency_risk.range_10y": "10y",
    "currency_risk.range_20y": "20y",
    "currency_risk.range_max": "Max",
    "currency_risk.hero_caption": "{quote} per {base} · today",
    "currency_risk.same_currency_warning": "Pick two different currencies to compare.",
    "currency_risk.no_data": "No exchange-rate history is available for {base}/{quote} right now.",
    "currency_risk.stale_warning": (
        "Showing the last successfully cached rate history - today's live refresh didn't "
        "come through, so this may be a day or more old."
    ),
    "currency_risk.band_label": "±1σ band",
    "currency_risk.avg_line_label": "period average {average}",
    "currency_risk.section_a_heading": "A — Where the rate sits in its own history",
    "currency_risk.section_a_why": (
        "The dashed line is the period average; the shaded band is ±1 standard deviation "
        "of the daily rate around it - a simple read on whether today's rate is rich or "
        "cheap relative to its own recent history."
    ),
    "currency_risk.section_a_caption": (
        "Percentile is today's rate's own rank within this window's daily closes (100th = "
        "the highest close in the window). Annualised volatility is the standard day-to-day "
        "measure (stdev of daily log returns × √252) - a different number from the level's "
        "own ±1σ band above it."
    ),
    "currency_risk.tile_today": "Today",
    "currency_risk.tile_average": "Period average",
    "currency_risk.tile_vs_average": "vs average",
    "currency_risk.tile_range": "Period range",
    "currency_risk.tile_percentile": "Percentile",
    "currency_risk.tile_vol": "Annualised vol",
    "currency_risk.percentile_value_en": "{n}{suffix}",
    "currency_risk.percentile_value_es": "{n}",
    "currency_risk.section_b_heading": "B — Holding-period risk: what one year of FX has done historically",
    "currency_risk.section_b_why": (
        "Every rolling 12-month change in this window, bucketed. Red = the base currency "
        "strengthened over that year (a drag on a foreign holding); green = it weakened (a "
        "tailwind). Bars carry their own count, never colour alone."
    ),
    "currency_risk.section_b_caption": (
        "The honest sizing question: over any single year, currency alone has historically "
        "moved an unhedged foreign holding by the \"worst 12m\" figure below - often more "
        "than a stock-picking edge is worth."
    ),
    "currency_risk.bucket_y_axis": "share of rolling 12-month windows",
    "currency_risk.bucket_lt_m10": "< −10%",
    "currency_risk.bucket_m10_m5": "−10 to −5%",
    "currency_risk.bucket_m5_0": "−5 to 0%",
    "currency_risk.bucket_0_p5": "0 to +5%",
    "currency_risk.bucket_p5_p10": "+5 to +10%",
    "currency_risk.bucket_gt_p10": "> +10%",
    "currency_risk.tile_worst": "Worst 12m move",
    "currency_risk.tile_best": "Best 12m move",
    "currency_risk.tile_swing": "Typical 12m swing (±1σ)",
    "currency_risk.not_enough_data_for_distribution": (
        "Not enough history in this range yet to compute a rolling 12-month distribution - "
        "try a longer range."
    ),
    "currency_risk.section_c_heading": "C — What it means for YOUR position",
    "currency_risk.section_c_why": (
        "Enter a position size and the three scenarios below price the FX leg alone - before "
        "any movement in the underlying asset itself."
    ),
    "currency_risk.section_c_caption": (
        "Described calculations, not advice - the position-sizing companion to the Top 200's "
        "own currency-exposure caption."
    ),

    # SECTION B, COMMIT B3 of instruction_top200_amendments_and_
    # currency_view.md (5 Oct 2026): the extra "margin of safety in
    # your currency" table, shown only when arriving from a Deep Dive
    # currency-risk note with a ticker.
    "currency_risk.mos_view_heading": "Margin of safety, {base} view ({ticker})",
    # PART 2 STEP 2.2 (Director, 8 Oct 2026, instruction_health_fixes_
    # chart_and_new_markets.md): "lists three results but not the
    # figure they start from. Add one line directly under the heading:
    # the stock's own margin of safety in its trading currency, the
    # same number the Deep Dive shows." `mos`/`currency` are the SAME
    # values _render_mos_view_table() already has in hand (both from
    # app.py's _resolve_ticker_mos_currency_live(), one source of
    # truth) - never a second, independently-fetched figure.
    "currency_risk.mos_view_starting_figure": (
        "Starting point: {ticker}'s own margin of safety in its trading currency "
        "({currency}) is {mos}."
    ),
    "currency_risk.mos_view_col_scenario": "Scenario",
    "currency_risk.mos_view_col_effect": "Currency effect",
    "currency_risk.mos_view_col_margin": "Resulting margin of safety",
    # Director, 8 Oct 2026 (delivered with the PUSH 1 go-ahead message):
    # "the currency-adjusted value in the stock's own trading currency
    # after each margin of safety."
    "currency_risk.mos_view_col_adjusted_value": "Currency-adjusted value",
    "currency_risk.mos_view_adjusted_value_explainer": (
        "What the estimate is worth to a {home} investor at that "
        "exchange rate, in today's {stock}."
    ),
    "currency_risk.mos_view_caption": (
        "{ticker}'s own margin of safety, described in {stock} terms converted through "
        "each scenario above - a described calculation, not a forecast."
    ),
    "currency_risk.mos_view_close_button": "Close",
    # Fix (Director, 6 Oct 2026 live-bug follow-up): "never show nothing"
    # when a ticker was requested but the table can't be shown - one
    # plain line naming why, instead of the section silently vanishing.
    "currency_risk.mos_view_unavailable_no_valuation": (
        "We couldn't confirm a valuation for {ticker} right now, so a currency view isn't available."
    ),
    "currency_risk.mos_view_unavailable_no_currency": (
        "We couldn't confirm {ticker}'s trading currency right now, so a currency view isn't available."
    ),
    "currency_risk.mos_view_unavailable_same_currency": "{ticker} is priced in your home currency.",
    "currency_risk.mos_view_unavailable_currency_mismatch": (
        "{ticker} is priced in {currency} - switch \"To\" to {currency} to see its currency view."
    ),
    "currency_risk.mos_view_unavailable_no_pair": (
        "A currency view for {ticker} isn't available for {base}/{quote} right now."
    ),
    "currency_risk.position_label": "Position size ({base})",
    "currency_risk.scenario_average_label": "If {base} reverts to the period average ({rate})",
    "currency_risk.scenario_plus_1sigma_label": "If {base} reaches +1σ ({rate})",
    "currency_risk.scenario_minus_1sigma_label": "If {base} falls to −1σ ({rate})",

    # A6 (27 Sep 2026, owner-directed, FINAL SPEC): PREPARED, NOT YET
    # WIRED INTO ANY LIVE PAGE. Beta still IS used in the live discount
    # rate today (capm_engine.resolve_discount_rate) - these two keys
    # are the copy the owner's spec calls for on the day the market-cap-
    # tier model actually replaces it ("beta stays visible on the page
    # for information, labelled as not used in valuation"), written now
    # so that swap is copy-ready rather than new design work, but not
    # referenced by any render function yet - wiring it in before the
    # swap ships would mislabel a rate beta still genuinely drives.
    "a6_future.beta_label": "Beta",
    "a6_future.beta_not_used_note": "Shown for information only - not used in this valuation.",

    # PART B STEP B3 (Director, 6 Oct 2026, instruction_portfolio_
    # scoring_and_currency_table.md): the v2 news-scoring method's own
    # explainer, shown under "How this score works" only while
    # HEALTH_NEWS_V2_LIVE is on - the v1 explainer just above (a plain
    # st.code() block, not localized) is untouched.
    "portfolio.health_explainer.v2_heading": "v2 news method (in effect now)",
    "portfolio.health_explainer.v2_body": (
        "Thesis component = fundamentals average only (no news blend) - "
        "capped at 30 only while a thesis-breaking event is still live "
        "(not yet decayed away).\n"
        "\n"
        "News weight decays in a straight line to exactly 0 - at 90 days "
        "for material/temporary/positive news, at 180 days for thesis-"
        "breaking news (the previous method never dropped below 0.5).\n"
        "\n"
        "The same event reported by several outlets, even across several "
        "days, counts once - grouped within 7 days of its own first "
        "report, never once per day.\n"
        "\n"
        "Overall Health Score adjustment: capped at 15 points unless a "
        "thesis-breaking event is still live, in which case the cap is "
        "55 (the same ceiling the previous method could reach)."
    ),

    # TASK 31 (Director-directed, owner request, 5 Nov 2026): "At purchase"
    # baseline display in Portfolio Health -> Holding detail - the locked
    # baseline_json captured at add time was stored but never shown.
    # Display only.
    "portfolio.at_purchase.heading": "At purchase",
    "portfolio.at_purchase.date": "Baseline date",
    "portfolio.at_purchase.price": "Price at purchase",
    "portfolio.at_purchase.intrinsic_value": "Intrinsic value at purchase",
    "portfolio.at_purchase.mos": "Margin of safety at purchase",
    "portfolio.at_purchase.iv_model_note": (
        "Calculated with the valuation model as it was on the purchase "
        "date (discount-rate design, growth rules, risk-free fixes all "
        "drift over time) - not directly comparable with today's model."
    ),
    "portfolio.at_purchase.quality_score": "Quality score at purchase",
    "portfolio.at_purchase.revenue_growth": "Revenue growth at purchase",
    "portfolio.at_purchase.earnings_growth": "Earnings growth at purchase",
    "portfolio.at_purchase.profit_margin": "Profit margin at purchase",
    "portfolio.at_purchase.roe": "ROE at purchase",
    "portfolio.at_purchase.debt_to_equity": "Debt/equity at purchase",
    "portfolio.at_purchase.fcf_growth": "FCF growth at purchase",
    "portfolio.at_purchase.dividend_rate": "Dividend rate at purchase",
    "portfolio.at_purchase.value_score_estimate": "Value Score at purchase (estimate)",
    "portfolio.at_purchase.value_score_note": (
        "Estimated range only - psychology wasn't saved at purchase, so "
        "this uses the formula's own -50/+50 clamp limits as the low/high "
        "bound, with discovery treated as unmeasured. Today's Top 200 "
        "cut-off is {cutoff} for comparison."
    ),
    "portfolio.at_purchase.cutoff_unavailable": "n/a (no pool selected yet)",

    # TASK 105 (Commodities, 18 Dec 2026).
    "nav.commodities": "Commodities",
    "commodities.title": "Commodities",
    "commodities.subtitle": (
        "Where each commodity sits in its cycle, what is pushing the price, "
        "and which companies on this site it helps or hurts. Prices update "
        "nightly, commentary weekly."
    ),
    "commodities.what_changed_title": "What changed this week",
    "commodities.what_changed_empty": "No label changes this week.",
    "commodities.one_month_move_title": "1-month move",
    "commodities.group.all": "All",
    "commodities.group.precious": "Precious metals",
    "commodities.group.industrial_metals": "Industrial metals",
    "commodities.group.energy": "Energy",
    "commodities.group.battery_nuclear": "Battery and nuclear",
    "commodities.group.grains": "Grains",
    "commodities.group.softs": "Softs",
    "commodities.group.livestock_dairy": "Livestock and dairy",
    "commodities.range.1y": "1Y", "commodities.range.5y": "5Y", "commodities.range.10y": "10Y",
    "commodities.label.tailwind": "Tailwind", "commodities.label.neutral": "Neutral",
    "commodities.label.headwind": "Headwind",
    "commodities.exposed_label": "Exposed:",
    "commodities.full_view_link": "Full view",
    "commodities.back_to_all": "Back to all commodities",
    "commodities.price_not_available": "Price not available",
    "commodities.price_not_available_stale": "Price not available (last price {date})",
    "commodities.proxy_label": "Proxy: {name}",
    "commodities.one_month": "1 month", "commodities.one_year": "1 year",
    "commodities.ten_year_range": "10-year range",
    "commodities.ten_year_low": "10-year low", "commodities.ten_year_high": "10-year high",
    "commodities.today": "Today",
    "commodities.price_and_producers_title": "Price and producers, indexed to 100",
    "commodities.chart_legend_commodity": "{name}",
    "commodities.chart_legend_producers": "{name} producers on this site",
    "commodities.view_in_short_title": "The view in short",
    "commodities.tailwinds_title": "Tailwinds",
    "commodities.headwinds_title": "Headwinds",
    "commodities.who_helps_title": "Who a higher price helps",
    "commodities.who_hurts_title": "Who a higher price hurts",
    "commodities.no_exposure_in_universe": "No company in this site's own universes with a confident, direct exposure.",
    "commodities.exposure_level.high": "High",
    "commodities.exposure_level.medium": "Medium",
    "commodities.exposure_level.low": "Low",
    "commodities.exposure_show_all_button": "Show all ({count})",
    "commodities.what_would_change_title": "What would change this view",
    "commodities.past_calls_title": "Past calls",
    "commodities.past_calls_note": (
        "Every change is dated and kept, with the price on that day, so "
        "readers can check how the calls turned out."
    ),
    "commodities.past_calls_empty": "No label changes recorded yet.",
    "commodities.footer_note": (
        "Tailwind and headwind describe pressure on the commodity price, not "
        "on any one company. A higher oil price helps producers and hurts "
        "airlines. Commentary is written by AI from dated sources and is not "
        "financial advice."
    ),
    "commodities.strength.strong": "Strong", "commodities.strength.medium": "Medium",
    "commodities.strength.weak": "Weak",
    "commodities.driver_type.recent": "Recent", "commodities.driver_type.long_term": "Long-term",
    "commodities.driver_mark.new": "New", "commodities.driver_mark.stronger": "Stronger",
    "commodities.driver_mark.weaker": "Weaker", "commodities.driver_mark.unchanged": "Unchanged",
    "commodities.source_and_date": "Source and date shown here",
    "commodities.unavailable_title": "Not available right now",
    "commodities.ai_off_note": "Commentary is not public yet.",

    # TASK 107 (Industries, 19 Dec 2026).
    "nav.industries": "Industries",
    "nav.more_industries_desc": "Bull or bear by industry, in every major market, with the drivers behind it.",
    "industries.title": "Industries",
    "industries.subtitle": (
        "Whether each industry is in a bull or bear phase, how long it has "
        "run, and what is driving it - across the USA, Australia, the UK, "
        "Europe, Canada and foreign US-listed companies."
    ),
    "industries.universe_filter_label": "Universe",
    "industries.group_filter_label": "Group",
    "industries.group.all": "All",
    "industries.search_label": "Search industries",
    "industries.search_placeholder": "Search by industry name",
    "industries.what_changed_title": "What changed",
    "industries.what_changed_empty": "No label changes in the last 2 weeks.",
    "industries.event.start": "phase started", "industries.event.end": "phase ended",
    "industries.phase.long_bull": "Long bull", "industries.phase.short_bull": "Short bull",
    "industries.phase.neutral": "Neutral", "industries.phase.short_bear": "Short bear",
    "industries.phase.long_bear": "Long bear", "industries.phase.no_label": "No label",
    "industries.label.long_bull": "Long bull", "industries.label.short_bull": "Short bull",
    "industries.label.neutral": "Neutral", "industries.label.short_bear": "Short bear",
    "industries.label.long_bear": "Long bear",
    "industries.reason.too_few_companies": "Too few companies",
    "industries.reason.not_enough_history": "Not enough history",
    "industries.since_date": "Since {date}", "industries.since_at_least": "At least {months} months",
    "industries.change_since_began": "Change since began:", "industries.pct_uptrend": "Companies in an uptrend:",
    "industries.tailwind": "Tailwind", "industries.headwind": "Headwind",
    "industries.updated": "Updated",
    "industries.full_view_link": "Full view",
    "industries.back_to_all": "Back to all industries",
    "industries.no_label_section_title": "No label yet ({n})",
    "industries.footer_note": (
        "Labels are set by fixed price rules alone, never by AI. Tailwind and "
        "headwind describe pressure on the industry as a whole, not on any "
        "one company. Commentary, where shown, is written by AI from dated "
        "sources and is not financial advice."
    ),
    "industries.all_universes_title": "Every industry, every universe",
    "industries.view_in_short_title": "The view in short",
    "industries.tailwinds_title": "Tailwinds", "industries.headwinds_title": "Headwinds",
    "industries.strength.strong": "Strong", "industries.strength.medium": "Medium",
    "industries.strength.weak": "Weak",
    "industries.driver_type.recent": "Recent", "industries.driver_type.long_term": "Long-term",
    "industries.source_and_date": "Source and date shown here",
    "industries.cycle_or_lasting_title": "Cycle or lasting change",
    "industries.cycle.cycle": "Cycle", "industries.cycle.lasting": "Lasting change", "industries.cycle.both": "Both",
    "industries.what_could_end_title": "What could end this",
    "industries.companies_title": "Companies",
    "industries.no_companies": "No companies currently classified here.",
    "industries.quality_in_bear_title": "Quality companies in this bear phase",
    "industries.fund_agrees": "US fund ({fund}) agrees.",
    "industries.fund_disagrees": "US fund ({fund}) shows {label}.",
    "industries.label_changed_since_explanation": (
        "Label changed {date}. Explanation due at the next refresh."
    ),
    "industries.chart_legend_line": "Industry line",
    "industries.chart_legend_average": "40-week average",
    "industries.disclaimer": (
        "Industry labels and drivers are produced from this site's own data "
        "and, where shown, AI commentary from dated public sources. This is "
        "not financial advice and not a recommendation to buy or sell any "
        "security."
    ),

    # TASK 108B (Temporary setback, Director-directed).
    "nav.temporary_setback": "Temporary setback",
    "nav.more_temporary_setback_desc": (
        "Companies whose price has fallen hard but look temporarily, not "
        "permanently, out of favour."
    ),
    "temp_setback.title": "Temporary setback",
    "temp_setback.subtitle": (
        "Companies shown on the Top 200 page whose price has fallen hard, "
        "that still pass six fixed checks for a sound business, and that AI "
        "judges a temporary - not lasting - setback, from dated headlines "
        "only."
    ),
    "temp_setback.filter_source_tab_label": "Source tab",
    "temp_setback.filter_universe_label": "Universe",
    "temp_setback.filter_cause_type_label": "Cause",
    "temp_setback.filter_all": "All",
    "temp_setback.source_tab.top_200": "Top 200",
    "temp_setback.source_tab.quality_on_sale": "Quality on sale",
    "temp_setback.source_tab.near_cutoff": "Near the cut-off",
    "temp_setback.source_tab.rising_stars": "Rising Stars",
    "temp_setback.source_tab.not_rated": "Not rated",
    "temp_setback.cause.leadership_change": "Leadership change",
    "temp_setback.cause.acquisition": "Acquisition",
    "temp_setback.cause.legal_regulatory": "Legal or regulatory",
    "temp_setback.cause.one_off_cost": "One-off cost",
    "temp_setback.cause.market_fear": "Market fear",
    "temp_setback.cause.cyclical_dip": "Cyclical dip",
    "temp_setback.empty": "No temporary setbacks found today.",
    "temp_setback.box_prefix": "Temporary setback",
    "temp_setback.box_none": "None identified",
    # TASK 121A2 (Director-directed, urgent, 27 Dec 2026) - PART A3's
    # display half: the "Forecasts: EPS next year +4.2%... (up)" card/
    # Deep Dive line (estimate_revision_render.py).
    "estimate_revision.forecast_line": "Forecasts: EPS next year",
    "estimate_revision.direction.up": "up",
    "estimate_revision.direction.down": "down",
    "estimate_revision.direction.flat": "flat",
    "estimate_revision_filter_label": "Estimates",
    # TASK 126 Director fix (30 Dec 2026): top100_render.py's own _t()
    # always looks up "top100." + key (see that function's own one-
    # line body) - these 4 keys above were added without that prefix,
    # so the Up/Flat/Down filter showed the raw key text itself
    # ("top100.estimate_revision_filter_label", etc.) instead of a
    # translation. Added here, ADDITIVELY - the un-prefixed keys above
    # stay exactly as they are for estimate_revision_render.py's own
    # un-prefixed card/Deep Dive line lookup, which this bug never
    # touched.
    "top100.estimate_revision_filter_label": "Estimates",
    "top100.estimate_revision.direction.up": "Up",
    "top100.estimate_revision.direction.down": "Down",
    "top100.estimate_revision.direction.flat": "Flat",
    "temp_setback.appears_on_label": "Appears on",
    "temp_setback.price_fall_label": "Price fall from 3-year high",
    "temp_setback.checks_passed_label": "Checks passed",
    "temp_setback.cause_label": "Cause",
    "temp_setback.why_temporary_label": "Why this looks temporary",
    "temp_setback.what_would_make_permanent_label": "What would make it permanent",
    "temp_setback.mos_label": "MOS", "temp_setback.quality_label": "Quality",
    "temp_setback.deep_dive_link_label": "Deep Dive",
    "temp_setback.sort_price_fall_desc": "Largest price fall first",
    "temp_setback.ai_pending": "Cause assessment pending.",
    "temp_setback.disclaimer": (
        "The six checks are computed by fixed rules; the cause, and whether "
        "it looks temporary, is AI commentary from dated public headlines "
        "only. This is not financial advice and not a recommendation to buy "
        "or sell any security."
    ),
    # TASK 115B (Director-directed, 25 Dec 2026, Part B) - "Temporary
    # setback V2". Extends the existing temp_setback.* namespace above
    # rather than a fresh one - same convention TASK 108B/108C already
    # established for this feature.
    "temp_setback.v2.colour.green": "Big opportunity",
    "temp_setback.v2.colour.light_green": "Opportunity",
    "temp_setback.v2.colour.amber": "Watch",
    "temp_setback.v2.colour.red": "Probably lasting",
    "temp_setback.v2.verdict.temporary": "temporary",
    "temp_setback.v2.verdict.lasting": "lasting",
    "temp_setback.v2.verdict.unclear": "unclear",
    "temp_setback.v2.confidence.high": "high",
    "temp_setback.v2.confidence.medium": "medium",
    "temp_setback.v2.confidence.low": "low",
    "temp_setback.v2.verdict_label": "Verdict",
    "temp_setback.v2.watch_label": "Watch",
    "temp_setback.v2.open_full_analysis": "Open full analysis",
    "temp_setback.v2.trigger_label": "Trigger",
    "temp_setback.v2.scope_label": "Company-specific or wider",
    "temp_setback.v2.damage_label": "Damage vs drop",
    "temp_setback.v2.can_absorb_label": "Can the business absorb it",
    "temp_setback.v2.earning_power_label": "Long-term earning power",
    "temp_setback.v2.precedent_label": "Precedent",
    "temp_setback.v2.market_vs_evidence_label": "Market view vs evidence",
    "temp_setback.v2.recovery_signals_label": "What would signal recovery",
    "temp_setback.v2.permanent_if_label": "Would become permanent if",
    "temp_setback.v2.sources_label": "Sources",
    "temp_setback.v2.also_in_top200": "Also in Top 200",
    "temp_setback.v2.disclaimer": (
        "A deeper AI analysis of this setback, from the same six checks plus dated public "
        "headlines - the opportunity colour is computed by fixed rules from the AI's own "
        "damage/verdict/confidence answers, never chosen by the AI itself. This is not "
        "financial advice and not a recommendation to buy or sell any security."
    ),
    # TASK 116 (Director-directed, 26 Dec 2026) - "Cyclical gems".
    "top100.tab_cyclical_gems": "Cyclical gems",
    "cyclical_gems.subtitle": (
        "Strong cyclical and commodity businesses near the bottom of their "
        "cycle that look likely to survive it and recover strongly."
    ),
    "cyclical_gems.empty": "No cyclical gems found today.",
    "cyclical_gems.box_prefix": "Cyclical company",
    "cyclical_gems.card_line_on_tab": "see Cyclical gems ({colour})",
    "cyclical_gems.card_line_reason": "{reason}",
    "cyclical_gems.colour.green": "Big opportunity",
    "cyclical_gems.colour.light_green": "Opportunity",
    "cyclical_gems.colour.amber": "Watch",
    "cyclical_gems.colour.red": "Probably structural",
    "cyclical_gems.colour.pending": "Assessment pending",
    "cyclical_gems.also_in_top200_badge": "\u2b50 Also in Top 200",
    "cyclical_gems.verdict_label": "Verdict",
    "cyclical_gems.watch_label": "Watch",
    "cyclical_gems.what_turns_label": "What turns the cycle",
    "cyclical_gems.peer_comparison_label": "Vs peers",
    "cyclical_gems.structural_label": "What would make this structural",
    "cyclical_gems.ai_pending": "Full analysis pending.",
    "cyclical_gems.disclaimer": (
        "The six checks are computed by fixed rules; the verdict (cyclical, "
        "structural, or unclear) and full analysis are AI commentary from "
        "dated public headlines only. This is not financial advice and not "
        "a recommendation to buy or sell any security."
    ),
}

ES = {
    # Part 5 (site-wide slim nav): shortened to match the EN nav row - see
    # the matching comment in the EN dict above.
    "nav.deep_dive": "Deep Dive",
    "nav.research": "Investigación",
    "nav.comparison": "Comparar",
    "nav.scanner": "Buscador",
    "nav.calendar": "Calendario de resultados",
    "nav.portfolio": "Cartera",
    "nav.tools": "\U0001F4B0 Herramientas de dinero",
    "nav.blog": "Blog",
    "nav.more": "Más",
    "nav.methodology": "Metodología",
    "nav.about": "Acerca de",
    "nav.track_record": "Historial",
    "nav.mobile_tools_label": "Herramientas",
    "nav.more_calendar_desc": "Quién presenta resultados esta semana, con los movimientos de puntuación antes/después.",
    "nav.more_track_record_desc": "Recibos fechados: qué calculó el sitio para cada acción, y cuándo.",
    "nav.more_methodology_desc": "Cómo se calcula cada puntuación y estimación, dato por dato.",
    "nav.more_about_desc": "Quién construye esto y por qué es gratis.",
    "nav.more_research_desc": "Una empresa a la vez, con la tesis y el veredicto completos.",
    "nav.more_comparison_desc": "Dos o más acciones, alineadas sobre los mismos cálculos.",
    "nav.more_blog_desc": "Artículos sobre acciones concretas y cómo funcionan los modelos.",
    "nav.more_top100_desc": "Doscientas empresas, seleccionadas por valor y clasificadas por el análisis de Claude.",
    "nav.more_commodities_desc": "Precios, impulsores y a quién ayuda o perjudica, para 12 materias primas clave.",

    "header.tagline": "Analiza cualquier acción en segundos.",
    "header.search_placeholder": (
        "Ingresa el ticker de la acción (p. ej., CSL.AX o AAPL, o CSL.AX "
        "BHP.AX para comparar)"
    ),
    "header.search_button": "Buscar",
    "header.search_caption": (
        "Un ticker = Análisis Profundo (Deep Dive). Dos o más "
        "(separados por coma o espacio) = Comparación en paralelo. Los "
        "tickers de la ASX (p. ej., CSL.AX) y de EE. UU. (p. ej., AAPL) se "
        "pueden combinar libremente."
    ),

    "lang.en": "EN",
    "lang.es": "ES",

    "account.sign_in": "Iniciar sesión",
    "account.sign_out": "Cerrar sesión",
    "account.subscribe": "Suscribirse",

    # SECTION B, COMMIT B1 of instruction_top200_amendments_and_
    # currency_view.md (5 Oct 2026): the home-currency account-bar
    # control's own strings.
    "account.home_currency_set": "Moneda local: {currency}",
    "account.home_currency_unset": "Moneda local: elegir",
    "account.home_currency_caption": (
        "La moneda desde la que inviertes. Se guarda en tu cuenta y se "
        "usa en todo el sitio."
    ),
    "account.home_currency_label": "Moneda local",
    "account.home_currency_placeholder": "Elige una moneda",

    "gate.not_configured": (
        "\U0001F512 Las suscripciones aún no están completamente "
        "configuradas - {feature_label} se desbloqueará aquí en "
        "cuanto lo estén. Vuelve a consultar pronto."
    ),
    "gate.locked_title": "\U0001F512 Suscríbete para desbloquear {feature_label}",
    "gate.subscribe_cta": "Suscríbete para seguir navegando",
    "gate.checkout_error": (
        "No se pudo conectar con el sistema de suscripciones en este "
        "momento - inténtalo de nuevo en unos minutos."
    ),
    "gate.signed_in_as": "Sesión iniciada como {email}.",
    "gate.google_signin": "Inicia sesión con Google para continuar",

    "gate.dd_full_breakdown_label": "el desglose completo del Deep Dive",
    "gate.dd_full_breakdown_teaser": (
        "Los puntajes de Calidad, Psicología, Descubrimiento y Trade "
        "Setup - el desglose completo de factores detrás del {score_word} "
        "de arriba."
    ),
    "gate.dd_reverse_dcf_label": "Lo que implica el precio - DCF inverso",
    "gate.dd_reverse_dcf_teaser": (
        "La tasa de crecimiento del FCF que el mercado está descontando "
        "actualmente para esta acción, junto con la tasa de crecimiento "
        "que asumió el propio modelo."
    ),
    "gate.rc_potential_label": "Potencial de la empresa - tus propias notas de investigación",
    "gate.rc_potential_teaser": (
        "Las calificaciones Bajo/Medio/Alto del autor y el análisis "
        "completo por escrito de cada empresa cubierta."
    ),

    "dd.verdict.base": (
        "Estimación del modelo: {iv} {ccy} frente al precio de {price} "
        "{ccy} ({mos} de margen de seguridad)"
    ),
    "dd.verdict.growth_suffix": (
        " — el mercado está descontando un {implied} de crecimiento; "
        "el modelo supone un {model}."
    ),
    "dd.verdict.plain_suffix": ".",
    "dd.verdict.default_note": (
        "Se basa en un dato predeterminado o estimado porque no había una "
        "cifra reportada disponible - consulta las notas más abajo."
    ),

    "dd.share_count_flagged": (
        "Nota: esta es una empresa de doble clase de acciones - el DCF y "
        "las cifras por acción usan el número total de acciones de la "
        "empresa, no solo el sharesOutstanding de esta cotización."
    ),
    "dd.share_count_rejected": (
        "Nota: se encontró un posible número de acciones de doble clase "
        "pero no se usó ({reason}) - las cifras usan el sharesOutstanding "
        "de esta cotización."
    ),
    "dd.market_cap_missing": (
        "Nota: capitalización de mercado no disponible - se asume la "
        "prima de micro-capitalización para la tasa de descuento."
    ),

    "dd.financials_mode": (
        "Modo financiero: se usa el beneficio neto en lugar del flujo de "
        "caja libre (los flujos de primas/depósitos no son efectivo del "
        "accionista)."
    ),
    "dd.financials_mode_retention": (
        "Retiene ~{pct}% de las ganancias para financiar un crecimiento "
        "del {g}% con un ROE del {roe}%."
    ),
    "dd.financials_fallback_caption": (
        "alternativa: base de flujo de caja - el float no se ha eliminado"
    ),

    "dd.growth_source_analyst_1y": "analista Yahoo (próximo año)",
    "dd.growth_source_analyst_1y_capped": "analista Yahoo (próximo año, limitado)",
    "dd.growth_source_analyst_1y_blend": (
        "Consenso del próximo año del analista ({consensus}%) combinado "
        "con el historial de FCF ({history}%, limitado al techo del nivel)"
    ),

    "scanner.japan_no_analyst_estimate_note": (
        "No hay estimaciones de analistas para la mayoría de las "
        "empresas japonesas - el valor justo usa el crecimiento "
        "pasado y es menos fiable."
    ),

    "dd.discount_breakdown": (
        "Descuento {rate}% = {rf}% tasa libre de riesgo ({rf_note}) + "
        "{premium}% prima por tamaño ({band}, {cap})"
    ),
    "dd.risk_free_note_rba_live": "RBA en vivo",
    "dd.risk_free_note_live": "en vivo",
    "dd.risk_free_note_fallback": "respaldo",

    "dd.fcf_oneoff_years_one": "el año más reciente reportado",
    "dd.fcf_oneoff_years_multi": "los últimos {n} años reportados",
    "dd.fcf_oneoff_normalized": (
        "Base de FCF normalizada - el flujo de caja operativo en {years} "
        "se vio distorsionado por partidas no recurrentes; base "
        "${normalised}/acción frente a ${raw}/acción sin ajustar."
    ),
    "dd.fcf_oneoff_capped_suffix": "(limitado a 3x la cifra bruta - una diferencia mayor parece un ciclo, no algo puntual)",

    "dd.error_fetch_failed": (
        "Los datos de mercado no están disponibles temporalmente - "
        "inténtalo de nuevo en unos minutos."
    ),

    "dd.chip.reverse_dcf": "DCF inverso",
    "dd.chip.moat": "Foso",
    "dd.chip.moat_scored": "Foso {score}",
    "dd.chip.ask_ai": "Preguntar a la IA",
    "dd.chip.insider": "Movimientos de insiders",
    "dd.chip.dividends": "Dividendos",
    "dd.chip.financials": "Financieros de 10 años",
    "dd.chip.peers": "Comparables",
    "dd.chip.scroll_cue": "Análisis completo abajo ↓",

    # Deep Dive first screen (pre-search) - see the EN block's comment.
    "dd.empty.headline": (
        "¿Cuánto vale esta empresa y es sensato comprarla ahora?"
    ),
    "dd.empty.sub": (
        "Un DCF en vivo construido con los propios flujos de caja de la "
        "empresa, un puntaje de calidad a partir de los fundamentales "
        "reportados, y una lectura de si el mercado tiene miedo o "
        "codicia - cada dato declarado, cada estimación señalada."
    ),
    "dd.empty.example": "Ejemplo de hoy",
    "dd.empty.open_full": "Ver el Análisis Profundo completo →",
    "dd.empty.drivers": "Qué lo impulsa",
    "dd.empty.price_word": "Precio",
    "dd.empty.iv_word": "vs. intrínseco",
    "dd.empty.mos_word": "margen de seguridad",
    "dd.empty.spark_cap": "Cierre de 6 meses",
    "dd.empty.f_quality": "Calidad",
    "dd.empty.f_moat": "Foso",
    "dd.empty.f_mood": "Ánimo del mercado",
    "dd.empty.f_attention": "Atención",

    "dd.kpi.price": "Precio",
    "dd.kpi.intrinsic_value": "Valor intrínseco",
    "dd.kpi.mos_label": "Margen de seguridad (descuento sobre el valor estimado)",
    # Matches the established glossary from the already-shipped ES
    # methodology page (site_content.py: "el Puntaje Value/Long") - kept
    # "Value"/"Long" untranslated, only "Score" -> "Puntaje", rather than
    # inventing a second, inconsistent Spanish name for the same score.
    "dd.kpi.value_score": "Puntaje Value",
    "dd.kpi.long_score": "Puntaje Long",
    "dd.kpi.signal": "Señal",

    "dd.kpi.value_score_help": (
        "Un puntaje de 0 a 100 que combina la calidad del negocio, la "
        "valoración frente al valor intrínseco, la psicología del "
        "mercado y la atención en vivo (noticias, redes sociales y "
        "búsquedas), ponderada para que ningún factor domine. La cifra "
        "de abajo (cuando aparece) es la misma fórmula que usan Scanner "
        "y Top 200, sin la atención en vivo de hoy, para poder comparar "
        "esta empresa línea a línea con esas páginas - ver Metodología."
    ),
    "dd.kpi.value_score_help_moat": (
        "Un puntaje de 0 a 100 que combina la calidad del negocio, la "
        "valoración frente al valor intrínseco, la psicología del "
        "mercado, la durabilidad del moat y la atención en vivo "
        "(noticias, redes sociales y búsquedas), ponderada para que "
        "ningún factor domine. La cifra de abajo (cuando aparece) es la "
        "misma fórmula que usan Scanner y Top 200, sin la atención en "
        "vivo de hoy, para poder comparar esta empresa línea a línea "
        "con esas páginas - ver Metodología."
    ),
    "dd.kpi.value_score_subline": (
        "Puntuación en Scanner y Top 200: {score} (sin la atención de hoy)"
    ),
    "dd.kpi.value_score_subline_moat_pending": (
        "con moat (pendiente del interruptor del Top 200): {score}"
    ),

    "dd.gauge.quality": "Calidad - {label}",
    "dd.gauge.psychology": "Psicología - {label}",
    "dd.gauge.discovery": "Descubrimiento - {label}",
    "dd.gauge.moat": "Foso - {label}",
    "dd.moat_pillars_measured": "{measured} de 4 pilares medidos{mode}",
    "dd.moat_pillars_mode_financials": " (modo financiero)",
    "dd.gauge.mos": "Margen de Seguridad",
    "dd.gauge.value_score": "Puntaje Value",
    "dd.gauge.long_score": "Puntaje Long - {label}",
    "dd.gauge.trade_setup": "Trade Setup - {label}",

    "hook.next_report": (
        "**{ticker} reporta el {date}.** Recibe el análisis de antes/"
        "después por correo cuando lo haga:"
    ),
    "hook.generic": "Recibe un aviso cuando cambien los números de {ticker}:",
    "hook.email_label": "Correo electrónico",
    "hook.email_placeholder": "tucorreo@ejemplo.com",
    "hook.notify_me": "Avisarme",
    "hook.invalid_email": "Esa dirección de correo no parece válida.",
    "hook.enter_code": "Ingresa el código de 6 dígitos enviado a {email}.",
    "hook.code_label": "Código de 6 dígitos",
    "hook.verify": "Verificar",
    "hook.resend": "Reenviar código",
    "hook.done": (
        "Listo — recibirás el análisis del reporte de {ticker}. Has "
        "iniciado sesión."
    ),

    "aigate.sign_in": "Inicia sesión para hacer una pregunta.",
    "aigate.temp_unavailable": (
        "Las funciones de IA no están disponibles en este momento - "
        "inténtalo de nuevo en unos minutos."
    ),
    "aigate.monthly_cap": (
        "Las funciones de IA alcanzaron el límite de uso de este mes - "
        "vuelve el próximo mes."
    ),
    "aigate.plus_monthly_limit": (
        "Ya usaste las {limit} preguntas incluidas este mes - se "
        "reinicia el día 1."
    ),
    "aigate.plus_daily_limit": (
        "Alcanzaste el límite de hoy de {limit} preguntas - vuelve mañana."
    ),
    "aigate.free_daily_limit": (
        "Ya usaste tus {limit} preguntas gratis de hoy - vuelve mañana, "
        "o suscríbete para 300 al mes."
    ),

    "email.announce.subject": "Nueva investigación en StocksDeepDive: {tickers}",
    "email.announce.heading": "Hay nueva investigación disponible",
    "email.announce.intro": (
        "El libro de trabajo de investigación Rational Compounder se "
        "actualizó el {date}. Haz clic en cualquier ticker de abajo para "
        "ver su página de investigación en vivo."
    ),
    "email.announce.th_ticker": "Ticker",
    "email.announce.th_change": "Qué cambió",
    "email.announce.tag_added": "Agregado",
    "email.announce.tag_updated": "Actualizado",
    "email.announce.footer": (
        "Solo información objetiva - este correo enlaza a datos y "
        "resultados de la calculadora calculados a partir de los datos "
        "indicados; no contiene recomendaciones para comprar, mantener o "
        "vender ningún valor. Recibes este correo porque solicitaste que "
        "se te avisara cuando esta investigación se actualice. Para "
        "darte de baja, responde STOP, o abre cualquier página de "
        "investigación de arriba y haz clic en \"Siguiendo - clic para "
        "dejar de seguir\" (o deja de seguir mientras tienes sesión "
        "iniciada) en el sitio."
    ),

    "dd.plain.value_score": (
        "En términos simples: un número que combina la calidad del "
        "negocio, el precio frente al valor estimado, la psicología de "
        "la multitud y la atención del mercado."
    ),
    "dd.plain.quality": (
        "En términos simples: qué tan sólido es el negocio subyacente - "
        "rentabilidad, solidez del balance y crecimiento - a partir de "
        "sus propios estados financieros."
    ),
    "dd.plain.psychology": (
        "En términos simples: si la multitud que opera esta acción "
        "ahora mismo se ve temerosa, tranquila o codiciosa, leído a "
        "partir del comportamiento reciente del precio."
    ),
    "dd.plain.discovery": (
        "En términos simples: cuánta atención está recibiendo esta "
        "acción ahora mismo, a partir del interés de búsqueda, las "
        "noticias y el volumen de operaciones."
    ),
    "dd.plain.moat": (
        "En términos simples: qué tan bien protegidas están las "
        "ganancias de este negocio frente a la competencia, según el "
        "retorno sobre el capital y la durabilidad del margen."
    ),
    "dd.plain.mos": (
        "En términos simples: cuánto más barato es el precio de hoy "
        "que lo que el modelo estima que vale el negocio."
    ),

    # SECTION B, COMMIT B2 of instruction_top200_amendments_and_
    # currency_view.md (5 Oct 2026): the currency-risk note directly
    # under the margin of safety.
    "dd.currency_note.signed_out": (
        "¿Inviertes desde otra moneda? Inicia sesión para ver qué le "
        "hace el movimiento de la moneda a este margen de seguridad."
    ),
    "dd.currency_note.no_home_set": "Elige tu moneda local para ver la vista de moneda.",
    "dd.currency_note.set_home_button": "Elegir moneda local",
    "dd.currency_note.not_available": (
        "La vista de moneda no está disponible para {stock}/{home} "
        "(no hay suficiente historial del tipo de cambio para este par)."
    ),
    "dd.currency_note.full": (
        "Moneda local {home}. Esta acción cotiza en {stock}. Si el tipo "
        "de cambio vuelve a su promedio de 10 años, el margen de "
        "seguridad sería de aproximadamente {avg}% (valor ajustado por "
        "moneda: {stock} {adj_avg}). Dentro del rango habitual del tipo "
        "de cambio, estaría entre {low}% (valor ajustado por moneda: "
        "{stock} {adj_low}) y {high}% (valor ajustado por moneda: {stock} "
        "{adj_high}). Un cálculo descrito, no una predicción."
    ),
    "dd.currency_note.change_button": "cambiar",
    "dd.currency_note.see_tool_button": "Ver la vista de moneda",
    "dd.currency_note.adjusted_value_explainer": (
        "Lo que vale la estimación para un inversor en {home} a ese tipo "
        "de cambio, en {stock} de hoy."
    ),

    "dd.chart.driving_score": "Qué impulsa el {score_word}",
    "dd.chart.points_score": "Puntos hacia el {score_word}",
    "dd.chart.driving_quality": "Qué impulsa la Calidad",
    "dd.chart.points_quality": "Puntos hacia Calidad",
    "dd.chart.driving_psychology": "Qué impulsa la Psicología",
    "dd.chart.points_psychology": "Puntos hacia Psicología",
    "dd.chart.driving_discovery": "Qué impulsa el Descubrimiento",
    "dd.chart.points_discovery": "Puntos hacia Descubrimiento",
    "dd.chart.driving_moat": "Qué impulsa el Foso",
    "dd.chart.points_moat": "Puntos hacia el Foso",
    "dd.chart.driving_trade_setup": "Qué impulsa el puntaje de Trade Setup",
    "dd.chart.points_trade_setup": "Puntos hacia el puntaje de Trade Setup",

    # Part 43 (ES): mismas claves nuevas que la versión en inglés arriba -
    # ver ese bloque para el contexto completo.
    "dd.driver.caption": (
        "Las barras muestran la influencia relativa de cada factor en el "
        "puntaje de esta empresa - los ingredientes son públicos, la "
        "receta es nuestra."
    ),
    "dd.driver.text_none": "Todavía no hay factores que mostrar para este puntaje.",
    "dd.driver.strong_positive": "contribuyente positivo fuerte",
    "dd.driver.solid_positive": "contribuyente positivo",
    "dd.driver.moderate_positive": "contribuyente moderado",
    "dd.driver.minor_positive": "contribuyente menor",
    "dd.driver.negligible_positive": "contribuyente insignificante",
    "dd.driver.strong_drag": "lastre significativo",
    "dd.driver.notable_drag": "lastre notable",
    "dd.driver.moderate_drag": "lastre moderado",
    "dd.driver.slight_drag": "lastre leve",
    "dd.driver.negligible_drag": "lastre insignificante",
    "dd.driver.gate_pass": "cumple",
    "dd.driver.gate_fail": "no cumple",

    "dd.history.title": "{score_word} en el tiempo",
    "dd.history.show_quality": "Mostrar Calidad",
    "dd.history.show_moat": "Mostrar Foso",
    "dd.history.mos_title": "Margen de seguridad en el tiempo",
    "dd.history.caption": "Calculado cada noche; los huecos son días en que la acción no fue escaneada.",

    "dd.price.title": "Últimos 6 meses",
    "dd.price.legend_price": "Precio",
    "dd.price.entry_zone": "Zona de entrada {value}",

    "dd.rdcf.heading": "Lo que implica el precio",
    "dd.rdcf.forecast_caption": "Un cálculo descrito a partir de datos indicados, no un pronóstico.",
    "dd.rdcf.implied_growth": "Crecimiento implícito",
    "dd.rdcf.model_growth": "Crecimiento del modelo",
    "dd.rdcf.marker_capped": "Marcador limitado a -10%/30% para mayor claridad.",
    "dd.rdcf.default_note": (
        "Se basa en un flujo de caja libre predeterminado o estimado - "
        "consulta la nota bajo Valor intrínseco más arriba."
    ),

    "dd.peer.heading": "Comparación con pares",
    "dd.peer.no_data": "Aún no hay datos de pares para {ticker} - todavía no está en un universo escaneado durante la noche.",
    "dd.peer.not_available_market": "La comparación con pares aún no está disponible para este mercado.",
    "dd.peer.provenance": "frente al escaneo nocturno de anoche (atención simplificada).",
    "dd.peer.no_rankable": "Aún no hay puntajes clasificables para este ticker.",
    "dd.peer.closest_peers": "Pares más cercanos - {source}",
    "dd.peer.compare_button": "Comparar estos →",
    "dd.peer.no_peers": "No se encontraron pares en {universe} para comparar.",
    "dd.peer.pct_top": "entre el {pct}% mejor",
    "dd.peer.pct_bottom": "entre el {pct}% más bajo",
    "dd.peer.of": "de",

    "dd.heading.dividends": "Dividendos",
    "dd.heading.insider": "Movimientos de insiders y capital",
    "dd.insider.not_available_market": "Los informes de insiders aún no están disponibles para este mercado.",
    "dd.heading.growth_economics": "Economía del crecimiento",
    "dd.growth_economics.not_available": "Los datos adicionales de la tarjeta aún no están disponibles.",

    "dd.actions.watchlist_button": "☆ Seguimiento",
    "dd.actions.alerts_button": "\U0001F514 Alertas",
    "dd.actions.checklist_button": "\U0001F4CB Lista de verificación",
    "dd.actions.follow_button": "\U0001F514 Seguir investigación",

    "dd.alert.expander": "\U0001F514 Avisarme cuando {ticker}...",
    "dd.alert.signin_prompt": (
        "Inicia sesión (arriba a la izquierda) para recibir un correo o "
        "una notificación push cuando los propios números calculados de "
        "{ticker} crucen una línea que elijas."
    ),

    "dd.checklist.expander": "\U0001F4CB Mi lista de verificación para {ticker}",
    "dd.checklist.signin_prompt": (
        "Inicia sesión (arriba a la izquierda) para llevar una lista de "
        "verificación privada previa a la compra y una nota de tesis "
        "para {ticker}."
    ),

    "dd.download.popover": "\U0001F4E5 Descargar datos",
    "dd.download.caption": "Todo lo de esta página para {ticker}, como una hoja de cálculo.",
    "dd.download.xlsx_button": "Libro de Compounder View (.xlsx)",
    "dd.download.csv_button": "Valoración + Puntajes (.csv)",
    "dd.download.xlsx_failed": "No se pudo generar el libro en este momento.",
    "dd.download.csv_failed": "No se pudo generar el CSV en este momento.",
    "dd.download.fair_value_omitted": (
        "Hoja de Fair Value omitida del libro - suscríbete para incluirla."
    ),

    "dd.copytext.button_label": "Copiar como texto",

    "gate.results_full_label": "los resultados completos de {page_label}",
    "gate.results_teaser": (
        "Valoración (Valor intrínseco, MOS), Calidad, Psicología, "
        "Descubrimiento y detalle de Trade Setup para cada acción de "
        "arriba."
    ),

    "dd.legend.quality": "Calidad",
    "dd.legend.moat": "Foso",
    "dd.legend.mos": "MOS",

    "dd.results.heading": "Reportado el {date} - antes/después",
    "dd.results.stale_warning": (
        "Las cifras \"después\" de abajo podrían aún basarse en un informe "
        "que Yahoo no ha terminado de procesar - se revisa automáticamente "
        "unos días después del informe; si estas cifras no cambiaron "
        "respecto a \"antes\", vuelve a comprobar en unos días."
    ),
    "dd.results.what_moved": "Qué cambió:",
    "dd.results.footer_caption": (
        "Una comparación calculada de antes/después a partir del propio "
        "sistema de puntuación del sitio - un cálculo descrito, no una "
        "recomendación."
    ),

    "signin.google_button": "Continuar con Google",
    "signin.or_divider": "o",
    "signin.email_label": "Correo electrónico",
    "signin.email_placeholder": "tucorreo@ejemplo.com",
    "signin.website_honeypot_label": "Sitio web",
    "signin.send_code_button": "Enviarme un código de acceso",
    "signin.code_label": "Código de 6 dígitos",
    "signin.code_placeholder": "123456",
    "signin.verify_button": "Verificar",
    "signin.resend_button": "Reenviar código",

    "email_auth.invalid_email": "Esa dirección de correo no parece válida.",
    "email_auth.not_configured": (
        "El inicio de sesión por correo no está disponible en este momento "
        "- prueba con Google."
    ),
    "email_auth.too_many_ip": (
        "Se solicitaron demasiados códigos desde esta conexión hoy - "
        "vuelve a intentarlo mañana."
    ),
    "email_auth.too_many_today": (
        "Se solicitaron demasiados códigos hoy - vuelve a intentarlo "
        "mañana."
    ),
    "email_auth.send_failed": (
        "No se pudo enviar el correo en este momento - vuelve a intentarlo."
    ),
    "email_auth.code_sent": (
        "Código enviado a {email} - revisa tu bandeja de entrada (y la "
        "carpeta de spam)."
    ),
    "email_auth.enter_code": "Ingresa el código de 6 dígitos del correo.",
    "email_auth.no_code": "No hay ningún código registrado - solicita uno nuevo.",
    "email_auth.too_many_attempts": (
        "Demasiados intentos fallidos - solicita un código nuevo."
    ),
    "email_auth.code_expired": "Ese código expiró - solicita uno nuevo.",
    "email_auth.wrong_code": "Código incorrecto - revisa el correo e inténtalo de nuevo.",
    "email_auth.signed_in": "Sesión iniciada.",

    "follow.notify_button": "Avisarme",
    "follow.caption": "Recibe un correo cuando se actualice el análisis de {ticker}.",
    "follow.enter_code_prompt": "Ingresa el código de 6 dígitos enviado a {email} para {ticker}.",
    "follow.following_label": "🔔 Siguiendo — clic para dejar de seguir",
    "follow.notify_label": "🔔 Avisarme cuando se actualice el análisis",
    "follow.save_failed": "No se pudo guardar en este momento - vuelve a intentarlo.",

    "blog.subscribe.already_heading": "Ya estás en la lista.",
    "blog.subscribe.already_body": "Recibirás la próxima nota de investigación por correo.",
    "blog.subscribe.heading": "Recibe la próxima nota de investigación por correo - gratis.",
    "blog.subscribe.email_placeholder": "tucorreo@ejemplo.com",
    "blog.subscribe.subscribe_button": "Suscribirse",
    "blog.subscribe.code_placeholder": "123456",
    "blog.subscribe.verify_button": "Verificar",
    "blog.subscribe.done": "Listo - ya estás en la lista.",
    "blog.subscribe.js_invalid_email": "Esa dirección de correo no parece válida.",
    "blog.subscribe.js_sending": "Enviando...",
    "blog.subscribe.js_checking": "Verificando...",
    "blog.subscribe.js_network_error": "No se pudo conectar con el servidor - vuelve a intentarlo.",
    "blog.subscribe.js_wrong_code_fallback": "Código incorrecto - inténtalo de nuevo.",

    "email.digest.subject_factual": "Tu lista de seguimiento en StocksDeepDive - actualización semanal",
    "email.digest.subject_signal": "Tu lista de seguimiento en StocksDeepDive - señales semanales",
    "email.digest.heading": "Tu lista de seguimiento esta semana",
    "email.digest.intro": (
        "Nueva puntuación semanal de las acciones que guardaste, al {date}. "
        "Haz clic en cualquier ticker para ver su Deep Dive completo en vivo."
    ),
    "email.digest.disclaimer_factual": (
        "Solo información factual y resultados de la calculadora - este "
        "correo describe datos y resultados de modelos calculados a partir "
        "de datos indicados; no contiene recomendaciones de comprar, "
        "mantener o vender ningún valor."
    ),
    "email.digest.disclaimer_general": (
        "Solo información general - no es asesoría financiera; los "
        "puntajes y señales son resultados de un modelo y no consideran tu "
        "situación personal."
    ),
    "email.digest.footer_note": (
        "Calculado sin datos de atención de noticias/redes sociales (la "
        "actualización semanal usa el modelo attention-lite). Recibes esto "
        "porque {email} guardó una lista de seguimiento en StocksDeepDive "
        "estando conectado. Para dejar de recibirlo, elimina todas las "
        "acciones de tu lista de seguimiento en el sitio."
    ),

    "email_signup.heading": "\U0001F4EC Recibe el próximo análisis por correo",
    "email_signup.sub": (
        "Un correo cuando se publique un nuevo análisis o una nueva "
        "entrada. Sin spam, cancela cuando quieras."
    ),
    "email_signup.email_placeholder": "tucorreo@ejemplo.com",
    "email_signup.submit_button": "Avisarme",
    "email_signup.subscribe_button": "Suscribirse",
    "email_signup.signed_in_confirmed": "Estás suscrito con {email}.",
    "email_signup.signed_in_pending": (
        "Revisa tu bandeja de entrada para confirmar {email} - te enviamos "
        "un enlace de confirmación."
    ),
    "email_signup.invalid_email": "Ingresa una dirección de correo válida.",
    "email_signup.not_configured": "La suscripción por correo no está disponible en este momento.",
    "email_signup.too_many": "Demasiados intentos hoy - vuelve a intentarlo mañana.",
    "email_signup.send_failed": "No se pudo enviar el correo de confirmación - vuelve a intentarlo.",
    "email_signup.already_confirmed": "Ya estás en la lista.",
    "email_signup.pending_resent": (
        "Ya estás en la lista - revisa tu bandeja de entrada para confirmar."
    ),
    "email_signup.sent": "Revisa tu bandeja de entrada y haz clic en el enlace para confirmar.",

    "email.newsletter_confirm.subject": "Confirma tus actualizaciones por correo de StocksDeepDive",
    "email.newsletter_confirm.heading": "Confirma tu correo",
    "email.newsletter_confirm.body": (
        "Haz clic abajo para empezar a recibir un correo cuando se publique "
        "un nuevo análisis o una nueva entrada."
    ),
    "email.newsletter_confirm.button": "Confirmar suscripción",
    "email.newsletter_confirm.ignore": (
        "Si no solicitaste esto, ignora este correo - no quedarás suscrito "
        "a menos que hagas clic en el enlace."
    ),

    "email.newsletter_notify.subject": "Nuevo en StocksDeepDive: {title}",
    "email.newsletter_notify.heading": "Nueva entrada",
    "email.newsletter_notify.cta": "Leerla →",
    "email.newsletter_notify.footer": (
        "Recibes esto porque {email} se suscribió a las actualizaciones por "
        "correo de StocksDeepDive."
    ),
    "email.newsletter_notify.unsubscribe": "Cancelar suscripción",

    "newsletter_confirm_page.body": (
        "Ya estás en la lista - te escribiremos cuando se publique un "
        "nuevo análisis o una nueva entrada."
    ),
    "newsletter_confirm_page.expired": (
        "Este enlace de confirmación ha expirado. Vuelve a suscribirte."
    ),
    "newsletter_confirm_page.invalid": "Este enlace de confirmación no es válido.",
    "newsletter_confirm_page.back": "Volver a StocksDeepDive",

    "newsletter_unsub_page.body": "No recibirás más correos de StocksDeepDive.",
    "newsletter_unsub_page.invalid": (
        "Este enlace para cancelar la suscripción no es válido (puede que "
        "ya se haya usado)."
    ),
    "newsletter_unsub_page.back": "Volver a StocksDeepDive",

    "alert.metric.mos_pct": "MOS",
    "alert.metric.value_score": "Puntaje Value",
    "alert.metric.quality": "Calidad",
    "alert.metric.moat": "Foso",
    "alert.metric.price": "Precio",
    "alert.metric.intrinsic_value": "Valor intrínseco",
    "alert.metric.moat_state": "Estado del foso",
    "alert.metric.valuation_label": "Valoración",
    "alert.op.crossed_above": "cruzó por encima de",
    "alert.op.crossed_below": "cruzó por debajo de",
    "alert.condition_numeric": "{label} {op} {threshold} (ahora {current})",
    "alert.condition_categorical": "{label} pasó a ser {value}",
    "alert.hit_message": (
        "{ticker} — condición cumplida: {condition}. Cálculo descrito, no "
        "una recomendación. Abrir el Deep Dive →"
    ),
    "email.alert.subject_one": "{n} condición de alerta cumplida esta noche",
    "email.alert.subject_many": "{n} condiciones de alerta cumplidas esta noche",
    "email.alert.heading_one": "{n} condición de alerta cumplida esta noche",
    "email.alert.heading_many": "{n} condiciones de alerta cumplidas esta noche",
    "email.alert.footer": (
        "Cada línea de arriba describe un cálculo que le pediste a "
        "StocksDeepDive que vigilara, a partir de los propios datos del "
        "sitio - no es una recomendación de comprar, mantener o vender "
        "ningún valor. Administra o elimina tus alertas en cualquier "
        "momento desde la página Deep Dive de una acción o desde Mi "
        "cartera &rarr; Mis alertas."
    ),
    "push.alert.body": "Toca para ver qué se activó en StocksDeepDive.",

    "email.results.subject": "{ticker} reportó el {date} - antes/después",
    "email.results.reported_on": "reportó el {date}",
    "email.results.no_moves": "No se calculó ningún cambio material.",
    "email.results.vs_line": "Puntaje Value ahora {vs}.",
    "email.results.footer": (
        "Una comparación calculada de antes/después a partir del propio "
        "sistema de puntuación del sitio - no es una recomendación de "
        "comprar, mantener o vender ningún valor. Antes/después completo "
        "en la página Deep Dive de arriba."
    ),
    "email.results.push_fallback": "{ticker} reportó el {date}.",

    "email.watchdog.subject": "Vigilante de cartera de StocksDeepDive: {tickers}",
    "email.watchdog.heading_one": "Vigilante de cartera - {n} posición cambió",
    "email.watchdog.heading_many": "Vigilante de cartera - {n} posiciones cambiaron",
    "email.watchdog.intro": (
        "Algo material se movió desde tu último resumen, al {date}. Haz "
        "clic en cualquier ticker para ver su Deep Dive completo en vivo."
    ),
    "email.watchdog.footer": (
        "Solo información factual - cada resumen de arriba describe datos "
        "y resultados de un modelo calculados a partir de datos "
        "indicados; no contiene recomendaciones de comprar, mantener o "
        "vender ningún valor, y está redactado por un modelo de IA a "
        "partir de tu tesis guardada y los propios datos del sitio, no "
        "por una persona. Recibes esto porque activaste el vigilante de "
        "IA para una cartera en StocksDeepDive - puedes desactivarlo en "
        "cualquier momento en la configuración de esa cartera."
    ),
    "email.ai_label": "Redactado por IA a partir de los datos del sitio - no es un consejo",
    "push.watchdog.title": "Vigilante de cartera: {tickers}",
    "push.watchdog.body": "Toca para ver qué cambió en StocksDeepDive.",
    "push.watchdog_thesis.title": "{ticker}: los resultados pueden cuestionar tu tesis",
    "push.watchdog_thesis.body": "Toca para ver qué punto de tu tesis afectan los últimos resultados.",

    "email.brief.subject_ai": "Tu resumen semanal de StocksDeepDive",
    "email.brief.heading": "Tu resumen semanal",
    "email.brief.intro": "Al {date}. Haz clic en cualquier ticker para ver su Deep Dive completo en vivo.",
    "email.brief.reporting_this_week": "Reporta esta semana:",
    "email.brief.full_calendar_link": "Calendario completo de resultados →",
    "email.brief.health_heading": "Salud de la cartera",
    "email.brief.posts_heading": "Nueva investigación esta semana",
    "email.brief.footer_note": (
        "Calculado sin datos de atención de noticias/redes sociales (este "
        "resumen usa el modelo attention-lite). Recibes esto porque "
        "{email} guardó una lista de seguimiento en StocksDeepDive "
        "estando conectado. Para dejar de recibirlo, elimina todas las "
        "acciones de tu lista de seguimiento en el sitio."
    ),

    "home.top5.kicker": "TOP 5 DE ESTA NOCHE",
    "home.top5.heading": "El top 5 de esta noche — {country}",
    "home.top5.country_au": "Australia",
    "home.top5.country_us": "EE. UU.",
    "home.top5.country_uk": "Reino Unido",
    "home.top5.country_ca": "Canadá",
    "home.top5.country_jp": "Japón",
    "home.top5.col_ticker": "Ticker",
    "home.top5.col_price": "Precio",
    "home.top5.col_value_score": "Value Score",
    "home.top5.col_valuation": "Valoración",
    "home.top5.col_universe": "Universo",
    "home.top5.caption": (
        "De los escaneos nocturnos más recientes en todos los universos "
        "cubiertos (diarios + semanales) — un resultado de ordenamiento a "
        "partir de cálculos descritos, no una recomendación. Tablas "
        "completas en el {link}"
    ),
    # Note: deliberately ends in "todavía." rather than "{country}." -
    # {country} can resolve to "EE. UU.", whose own trailing period would
    # otherwise double up with the sentence's.
    "home.top5.no_scan": "No hay un escaneo nocturno reciente para {country} todavía.",
    "home.top5.as_of": "al {day}",

    # Top 100 Commit 4 (25 Sep 2026, owner-reported): homepage teaser
    # for the now-public Top 100 page - matches the EN keys above.
    "home.top100_teaser.kicker": "LISTA DE CALIDAD PUNTUADA POR IA",
    "home.top100_teaser.heading": "Top 200 — el top 5 de hoy por Research Score",
    "home.top100_teaser.col_rank": "#",
    "home.top100_teaser.col_ticker": "Ticker",
    "home.top100_teaser.col_company": "Empresa",
    "home.top100_teaser.col_score": "Research Score",
    "home.top100_teaser.col_sentiment": "Sentimiento",
    "home.top100_teaser.caption": (
        "Puntuación cualitativa asistida por IA en diez dimensiones de "
        "calidad, combinada con la valoración — un resultado de "
        "ordenamiento a partir de cálculos descritos, no una "
        "recomendación. {link}"
    ),
    "home.top100_teaser.cta": "Ver el Top 200 completo",

    # Next-batch instruction, Part 1: ES translations matching the EN keys
    # added above, term for term against the live EN copy.
    "home.hero.title_factual": "Los <em>datos y modelos</em> detrás de un juicio de valoración.",
    "home.hero.sub_factual": (
        "Valores intrínsecos en vivo, cálculos de calidad, y lecturas de "
        "psicología y descubrimiento &mdash; calculados para cualquier "
        "acción de la ASX o EE. UU., con <b>cada dato declarado y cada "
        "estimación señalada</b>. El juicio sigue siendo tuyo."
    ),
    "home.hero.title_signal": "Descubre cuánto <em>vale</em> una acción &mdash; y si ahora es un momento sensato para entrar.",
    "home.hero.sub_signal": (
        "Un puntaje que combina <b>valor, calidad, psicología de la "
        "multitud y atención del mercado</b> &mdash; calculado en vivo "
        "para cualquier acción de la ASX o EE. UU. Sin ruido ni supuestos "
        "ocultos: cada número estimado está señalado."
    ),
    "home.hero.search_aria": "Buscar ticker",
    "home.hero.search_placeholder": "CSL.AX o AAPL  ·  o dos tickers para comparar: CSL.AX BHP.AX",
    "home.hero.analyze_button": "Analizar",
    "home.hero.search_hint": (
        "Un ticker = Deep Dive completo &middot; Dos o más = comparación "
        "en paralelo &middot; ASX + EE. UU. mezclados libremente"
    ),

    "home.toolkit.kicker": "EL KIT DE HERRAMIENTAS",
    "home.toolkit.h2": "Seis formas de empezar. Un solo modelo consistente.",
    "home.toolkit.secsub_factual": (
        "Cada herramienta usa el mismo motor &mdash; el mismo modelo DCF, "
        "el mismo cálculo de calidad, la misma lectura de psicología "
        "&mdash; así que los números siempre concuerdan entre sí."
    ),
    "home.toolkit.secsub_signal": (
        "Cada herramienta usa el mismo motor &mdash; el mismo DCF, las "
        "mismas pruebas de calidad, la misma lectura de psicología "
        "&mdash; así que los números siempre concuerdan entre sí."
    ),
    "home.toolkit.card1_title": "Deep Dive de la acción",
    "home.toolkit.card1_desc_factual": (
        "El panorama completo de un ticker: valor intrínseco frente al "
        "precio de hoy, qué impulsa el Value Score, y lecturas de "
        "psicología y descubrimiento &mdash; cada dato declarado."
    ),
    "home.toolkit.card1_desc_signal": (
        "El panorama completo de un ticker: valor intrínseco frente al "
        "precio, qué impulsa el Long Score, la psicología de la multitud "
        "y una zona de entrada técnica con stop y objetivos."
    ),
    "home.toolkit.card2_title": "Comparación en paralelo",
    "home.toolkit.card2_desc_factual": (
        "Dos o más tickers alineados sobre cálculos idénticos &mdash; "
        "valor intrínseco, cálculo de calidad, psicología &mdash; como "
        "barras de datos con código de color."
    ),
    "home.toolkit.card2_desc_signal": (
        "Dos o más tickers alineados sobre criterios idénticos &mdash; "
        "valoración, calidad, sentimiento, tendencia, entrada &mdash; "
        "como barras con código de color y etiquetas de veredicto."
    ),
    "home.toolkit.card3_title": "Escáner de acciones",
    "home.toolkit.card3_desc_factual": (
        "Un índice completo &mdash; ASX 200, S&amp;P 500 y más &mdash; "
        "como una tabla de datos ordenable, calculada cada noche, con un "
        "filtro de sector opcional. Ordenar es puramente aritmético."
    ),
    "home.toolkit.card3_desc_signal": (
        "Clasifica un índice completo &mdash; ASX 200, S&amp;P 500 y más "
        "&mdash; por Long Score, con un filtro de sector opcional. "
        "Encuentra qué mirar, no solo revisa lo que ya tienes."
    ),
    "home.toolkit.card4_title": "Investigación Rational Compounder",
    "home.toolkit.card4_desc_factual": (
        "Investigación hecha a mano sobre compounders seleccionados "
        "&mdash; una década de resultados reportados, cuatro modelos de "
        "valor razonable, e historias de empresas documentadas."
    ),
    "home.toolkit.card4_desc_signal": (
        "Investigación hecha a mano, al estilo Buffett/Munger, sobre "
        "compounders seleccionados &mdash; una década de resultados, "
        "cuatro métodos de valor razonable, y un juicio escrito sobre "
        "cada negocio."
    ),
    "home.toolkit.card5_title": "Mi cartera",
    "home.toolkit.card5_desc_factual": (
        "Sigue lo que realmente posees frente al precio y los "
        "fundamentos del día en que compraste &mdash; privado para tu "
        "cuenta conectada, requiere inicio de sesión."
    ),
    "home.toolkit.card5_desc_signal": (
        "Agrega lo que realmente posees y fija la base del día de compra "
        "&mdash; privado solo para tu cuenta conectada, requiere inicio "
        "de sesión."
    ),

    # Part 5 (home tiles, Option C) - Spanish counterparts, see the EN
    # dict's matching comment for what fills {count}/{latest}/{universes}.
    "home.tiles.free_badge": "GRATIS",
    "home.tiles.deepdive_title": "Deep Dive",
    "home.tiles.deepdive_desc": (
        "Cualquier ticker, el análisis completo &mdash; valoración, "
        "calidad, foso, psicología, alertas."
    ),
    "home.tiles.deepdive_stat": "{count} tickers cubiertos",
    "home.tiles.research_title": "Investigación hecha a mano",
    "home.tiles.research_desc": (
        "Una empresa a la vez, semanas de trabajo cada una &mdash; tesis, "
        "valoración y veredicto escritos en su totalidad."
    ),
    "home.tiles.research_stat": "{count} empresas &middot; última: {latest}",
    "home.tiles.scanner_title": "Buscador de acciones",
    "home.tiles.scanner_desc": (
        "Cada acción puntuada cada noche en valor, calidad y foso "
        "&mdash; ordenable, filtrable, exportable."
    ),
    "home.tiles.scanner_stat": "{count} acciones &middot; {universes} universos",
    "home.tiles.compare_title": "Comparar",
    "home.tiles.compare_desc": (
        "Dos o más tickers alineados sobre cálculos idénticos &mdash; "
        "valoración, calidad, foso &mdash; como datos con código de color."
    ),
    "home.tiles.portfolio_title": "Mi cartera",
    "home.tiles.portfolio_desc": (
        "Tus posiciones revisadas cada noche &mdash; ingresos, ETFs, "
        "prueba de estrés, vigilante con IA."
    ),
    "home.tiles.portfolio_stat": "{count} herramientas incluidas",
    "home.tiles.tools_title": "Herramientas de dinero",
    "home.tiles.tools_desc": (
        "Calculadoras gratuitas &mdash; empezando por el Planificador de "
        "presupuesto: tu presupuesto familiar en un minuto, y luego en "
        "qué se convertirían esos ahorros invertidos en un fondo índice."
    ),
    "home.tiles.tools_stat": "{count} herramienta &middot; más próximamente",
    "home.tiles.free_signin_badge": "GRATIS &middot; INICIA SESIÓN",
    "home.banner.new_badge": "NUEVO &middot; GRATIS &middot; INICIA SESIÓN",

    "home.banner.tools_title": "\U0001F4B8 ¿Cuánto valdría tu presupuesto mensual en 10 años?",
    "home.banner.tools_pitch": (
        "Escribe tu presupuesto familiar en un minuto y ve el ahorro "
        "$/mes y $/año &mdash; y luego en qué se convertiría ese ahorro "
        "si se invirtiera en un fondo índice en lugar de quedarse en el "
        "banco."
    ),
    "home.banner.money_in_label": "Ingresos / mes",
    "home.banner.money_out_label": "Gastos / mes",
    "home.banner.headline_10y": "En 10 años, historial de {index} &#8776; {amount}",
    "home.banner.headline_empty": "Escribe ingresos/gastos para ver la cifra a 10 años.",
    "home.banner.build_plan_button": "Crear mi plan completo &rarr;",
    "home.banner.tools_cta": "Crear mi plan completo &rarr;",
    "home.banner.tools_cap": "herramienta gratis &middot; toma 2 minutos",

    "home.banner.spotlight_kicker": "HERRAMIENTAS DE DINERO &middot; {n} DE 4",
    "home.banner.utilities_title": "⚡ ¿Cuánto te está costando realmente tu factura de luz?",
    "home.banner.utilities_pitch": (
        "Escanea la factura &mdash; comparamos todos los planes disponibles "
        "para tu código postal según tu propio consumo, y mostramos el "
        "ahorro invertido."
    ),
    "home.banner.utilities_cta": "Revisar mi factura &rarr;",
    "home.banner.utilities_cap": "primera revisión gratis &middot; inicia sesión",
    "home.banner.debt_recycling_title": "\U0001F4B0 ¿Invertir el efectivo, dejarlo en la cuenta offset o pedir prestado para invertir?",
    "home.banner.debt_recycling_pitch": (
        "Las cuatro estructuras calculadas después de impuestos, con los "
        "puntos de equilibrio &mdash; para ver cuál gana realmente."
    ),
    "home.banner.debt_recycling_cta": "Calcular la decisión &rarr;",
    "home.banner.debt_recycling_cap": "gratis con una cuenta",
    "home.banner.super_title": "\U0001F3E6 ¿De verdad vale la pena ese aporte voluntario extra?",
    "home.banner.super_pitch": (
        "Proyecta tu saldo de super con y sin aportes extra, la brecha "
        "impositiva y el tope concesional &mdash; antes de cambiar nada."
    ),
    "home.banner.super_cta": "Proyectar mi super &rarr;",
    "home.banner.super_cap": "gratis con una cuenta",

    "home.portfolio_band.spotlight_kicker": "MI CARTERA &middot; {n} DE 4",
    "home.portfolio_band.badge": "GRATIS CON UNA CUENTA",
    "home.portfolio_band.stress_test_title": "\U0001F9EA ¿Qué le haría la crisis de 2008 a tu combinación?",
    "home.portfolio_band.stress_test_pitch": (
        "Tu combinación exacta puesta a prueba con la crisis de 2008, el "
        "COVID y la subida de tasas de 2022 &mdash; además de una "
        "simulación de 5.000 corridas."
    ),
    "home.portfolio_band.stress_test_cta": "Ponla a prueba &rarr;",
    "home.portfolio_band.toll_title": "\U0001FA99 ¿Piensas vender para comprar algo mejor?",
    "home.portfolio_band.toll_pitch": (
        "Mira el peaje fiscal de cambiar de posición, y si realmente "
        "supera su propio umbral antes de mover nada."
    ),
    "home.portfolio_band.toll_cta": "Calcular un cambio &rarr;",
    "home.portfolio_band.income_title": "\U0001F4B0 ¿Cuánto te paga realmente tu cartera?",
    "home.portfolio_band.income_pitch": (
        "Cada dividendo, ajustado con los créditos de franking &mdash; el "
        "ingreso antes y después de impuestos."
    ),
    "home.portfolio_band.income_cta": "Ver mis ingresos &rarr;",
    "home.portfolio_band.etfs_title": "\U0001F9FA ¿Qué hay realmente dentro de tus fondos?",
    "home.portfolio_band.etfs_pitch": (
        "Las participaciones, las comisiones y los solapamientos con tus "
        "acciones directas, más un proyector de escenarios."
    ),
    "home.portfolio_band.etfs_cta": "Ver por dentro &rarr;",
    "home.portfolio_band.footer": (
        "&hellip;además de revisiones nocturnas de salud, el vigilante con "
        "IA, alertas y seguimiento de progreso &mdash; {n} herramientas "
        "dentro &middot; {link}"
    ),
    "home.portfolio_band.footer_link": "Abrir Mi Cartera &rarr;",

    "tools.page_title": "\U0001F4B0 Herramientas de dinero",
    # Part 45: repurposed for the Option A hub tagline - see the EN
    # block's comment (literal "—", never an &mdash; entity, since
    # this string is html.escape()'d before going into raw HTML).
    # RESTORED 19 Sep 2026 (grid-fix follow-up) - see the EN block's own
    # comment above this same key for the root cause.
    "tools.page_subtitle": "Calculadoras gratuitas para el dinero alrededor de tu inversión — presupuesto, facturas, offset, super, propiedad y divisas. Cálculos descritos a partir de tus datos, nunca son un consejo.",
    # Part 45: repurposed for the Option C (signed-out) hub tagline.
    # Grid-fix follow-up (19 Sep 2026): "Cuatro" -> "Cinco" - see the EN
    # block's own comment above this same key.
    "tools.signin_prompt": "Cinco calculadoras gratuitas — cuenta gratis, sin tarjeta, sin spam.",
    "tools.registry_stat": "{count} herramienta &middot; más próximamente",
    # TASK 60 (15 Nov 2026): ES DRAFT, not professionally reviewed (same
    # convention as every other ES string in this block).
    "signin_wall.prompt": "Inicia sesión para ver esto.",
    "signin_wall.free_note": "Iniciar sesión es gratis — sin tarjeta, sin spam.",
    # Currency Risk hub tile - ES DRAFT, not professionally reviewed (same
    # convention as every other ES batch in this file). See the EN block's
    # own comment above these same keys.
    "tools.hub.currency_risk_title": "Riesgo cambiario",
    "tools.hub.currency_risk_badge": "GRATIS · SIN INICIO DE SESIÓN",
    "tools.hub.currency_risk_blurb": (
        "Cuánto puede mover tu moneda — no tus acciones — una posición sin "
        "cobertura. Vista a 10 años, promedio, volatilidad y tu posición "
        "en dólares."
    ),
    "tools.hub.currency_risk_teaser": (
        'ej. el AUD en el percentil 31 de su década → reversión ≈ '
        '<b style="color:#fb7185">−4,9%</b> en tenencias en USD'
    ),
    "tools.tool_error": "{tool} tuvo un error y no se pudo cargar &mdash; las demás herramientas siguen funcionando. Ha quedado registrado; inténtalo de nuevo en breve.",

    # Part 45 (Money Tools landing rework, Options A + C) - see the EN
    # block's comment for the html.escape()/literal-character reasoning.
    "tools.hub.budget_planner_blurb": "Escribe el presupuesto familiar en un minuto — ve el ahorro mensual y anual, y en qué se convertiría si se invirtiera.",
    "tools.hub.budget_planner_teaser": 'ej. <b>$1.240/mes</b> de sobra → <b>$214k</b> en 10 años a rendimientos indexados',
    "tools.hub.utilities_blurb": "Sube una foto de la factura — ¿pagas solo por lo que usas? Tarifas comparadas con ofertas típicas.",
    "tools.hub.utilities_teaser": "lee la factura en memoria · no se guarda nada",
    "tools.hub.debt_recycling_blurb": "Dónde rinde más una suma extra: offset de la hipoteca, invertirla, o reciclaje de deuda.",
    "tools.hub.debt_recycling_teaser": 'ej. el offset ahorra <b>$3.1k/año</b> al 6,1% — después de impuestos',
    "tools.hub.super_blurb": "Saldo al jubilarte, con y sin sacrificio salarial adicional — topes verificados.",
    "tools.hub.super_teaser": 'ej. +$200/mes de sacrificio → <b>+$96k</b> a los 60',
    # ES DRAFT, not professionally reviewed (same convention as the rest
    # of this file's Spanish copy - see e.g. the News-tab block below).
    "tools.hub.property_vs_index_blurb": "¿Comprar una propiedad de inversión, o poner el mismo efectivo en el S&P 500? Ambos después de impuestos, más el alquiler de equilibrio.",
    "tools.hub.property_vs_index_teaser": 'ej. $300k de efectivo + $700k de préstamo → <b>+{property}</b> propiedad vs <b>+{index}</b> índice en 10 años',
    "tools.hub.signin_cta": "Inicia sesión gratis para usarlas",

    "tools.budget.title": "Planificador de presupuesto",
    "tools.budget.subtitle": (
        "Escribe un presupuesto familiar en un minuto, ve el ahorro "
        "$/mes y $/año, y luego en qué se habría convertido ese ahorro "
        "invertido en un fondo índice &mdash; además de lo que cuesta "
        "cada categoría de gasto en interés compuesto perdido. "
        "Educativo, nunca un consejo."
    ),
    "tools.budget.money_in": "Ingresos / mes",
    "tools.budget.categories_kicker": "Gastos &mdash; omite lo que no aplique",
    "tools.budget.cat.mortgage": "Hipoteca / alquiler",
    "tools.budget.cat.transport": "Transporte (auto, combustible, pasajes)",
    "tools.budget.cat.food": "Comida y supermercado",
    "tools.budget.cat.utilities": "Servicios (luz, agua, internet, teléfono)",
    "tools.budget.cat.insurance": "Seguros",
    "tools.budget.cat.health": "Salud",
    "tools.budget.cat.education": "Colegio / cuidado infantil",
    "tools.budget.cat.subscriptions": "Suscripciones",
    "tools.budget.cat.fun": "Ocio, salidas, pasatiempos",
    "tools.budget.cat.other": "Todo lo demás",
    "tools.budget.results_kicker": "Resultados en vivo",
    "tools.budget.results_in": "Ingresos",
    "tools.budget.results_out": "Gastos",
    "tools.budget.results_savings_month": "Ahorro $/mes",
    "tools.budget.results_savings_year": "Ahorro $/año",
    "tools.budget.results_rate": "Tasa de ahorro",
    "tools.budget.compounding_note": (
        "Cada línea muestra en qué se convertiría ese gasto si se "
        "invirtiera en su lugar &mdash; no para decir que dejes de "
        "vivir, sino para poner precio a la decisión."
    ),
    "tools.budget.category_stat": "{years} años invertido &#8776; {amount}",
    "tools.budget.projection_title": "\U0001F4C8 Si esos ahorros se invirtieran&hellip;",
    "tools.budget.index_us": "\U0001F1FA\U0001F1F8 S&amp;P 500",
    "tools.budget.index_au": "\U0001F1E6\U0001F1FA ASX 200",
    "tools.budget.years_label": "Años",
    "tools.budget.horizon_headline": "en {years} años ({year})",
    "tools.budget.chart_year_axis": "Año",
    "tools.budget.figure_cautious_label": "Cauteloso &middot; 6%/año",
    "tools.budget.figure_historical_label": "Historial de {index} &middot; {rate}/año",
    "tools.budget.figure_deposits_label": "Solo depósitos &middot; sin crecimiento",
    "tools.budget.assumption_note": (
        "Al promedio histórico de retorno total del {index} de "
        "&#126;{rate}/año (dividendos reinvertidos), antes de impuestos "
        "y comisiones del fondo. Es historial, no una predicción."
    ),
    "tools.budget.disclaimer": (
        "Un cálculo descrito a partir de retornos históricos de índices "
        "&mdash; los mercados también caen; el promedio pasado no es una "
        "predicción ni un consejo. Solo educativo."
    ),
    "tools.budget.saved_note": "Guardado automáticamente en tu cuenta.",
    "tools.budget.chart_invested": "Invertido",
    "tools.budget.chart_saved": "Solo ahorrado",

    "tools.budget.manage_categories_expander": "Administra tus categorías",
    "tools.budget.manage_categories_heading": "Tus categorías personalizadas",
    "tools.budget.rename_category_label": "Nombre de la categoría",
    "tools.budget.rename_category_button": "Renombrar",
    "tools.budget.hide_category_button": "Ocultar",
    "tools.budget.category_renamed_toast": "Renombrada.",
    "tools.budget.category_hidden_toast": "Oculta.",
    "tools.budget.add_category_label": "Agregar una categoría",
    "tools.budget.add_category_name_label": "Nombre de la categoría",
    "tools.budget.add_category_icon_label": "Emoji (opcional)",
    "tools.budget.add_category_button": "Agregar",
    "tools.budget.category_added_toast": "Agregada.",
    "tools.budget.add_category_error_label_required": "Ingresa un nombre.",
    "tools.budget.add_category_error_label_too_long": "Usa menos de 30 caracteres para el nombre.",
    "tools.budget.add_category_error_duplicate": "Ya tienes una categoría con ese nombre.",
    "tools.budget.add_category_error_limit_reached": "Puedes tener hasta 10 categorías personalizadas - oculta una para agregar otra.",
    "tools.budget.add_category_error_no_email": "Inicia sesión para agregar una categoría.",
    "tools.budget.add_category_error_not_found": "Esa categoría ya no existe.",

    "tools.budget.tab_plan": "Plan",
    "tools.budget.tab_ledger": "Registro",
    "tools.budget.tab_insights": "Análisis",
    "tools.budget.ledger.month_label": "Mes",
    "tools.budget.ledger.grid_date": "Fecha",
    "tools.budget.ledger.grid_what": "Qué",
    "tools.budget.ledger.grid_category": "Categoría",
    "tools.budget.ledger.grid_amount": "Importe",
    "tools.budget.ledger.amount_help": "Usa un signo menos para un reembolso.",
    "tools.budget.ledger.save_button": "Guardar",
    "tools.budget.ledger.unsaved_changes": "{n} cambios sin guardar",
    "tools.budget.ledger.saved_toast": "Guardado.",
    "tools.budget.ledger.export_csv": "Exportar CSV",
    "tools.budget.ledger.empty_month": (
        "Nada registrado en {month} todavía. Escribe abajo o importa desde tu banco."
    ),
    "tools.budget.ledger.error_heading": "No se pudo guardar - corrige estas filas:",
    "tools.budget.ledger.error_date_out_of_month": (
        "Fila {row}: la fecha debe estar dentro de {month}."
    ),
    "tools.budget.ledger.error_date_missing": "Fila {row}: se requiere una fecha.",
    "tools.budget.ledger.error_what_too_long": (
        "Fila {row}: \"Qué\" debe tener 80 caracteres o menos."
    ),
    "tools.budget.ledger.error_amount_required": (
        "Fila {row}: se requiere un importe y no puede ser cero."
    ),
    "tools.budget.ledger.delete_all_expander": "Eliminar todos mis datos del registro",
    "tools.budget.ledger.delete_all_warning": (
        "Esto elimina permanentemente cada fila que hayas registrado o "
        "importado para esta cuenta. No se puede deshacer."
    ),
    "tools.budget.ledger.delete_all_button": "Eliminar todos mis datos del registro",
    "tools.budget.ledger.delete_all_confirm": "Sí, eliminar todo",
    "tools.budget.ledger.delete_all_cancel": "Cancelar",
    "tools.budget.ledger.delete_all_done": "Se han eliminado todos los datos de tu registro.",
    "tools.budget.ledger.category_removed": "(categoría eliminada)",
    "tools.budget.ledger.tile_spent_label": "Gastado hasta ahora",
    "tools.budget.ledger.tile_spent_of_plan": "de {plan} planeado",
    "tools.budget.ledger.tile_left_label": "Queda por gastar",
    "tools.budget.ledger.tile_left_over": "{amount} sobre el plan",
    "tools.budget.ledger.tile_safe_label": "Seguro gastar por día",
    "tools.budget.ledger.tile_safe_at_plan": "ya al límite del plan",
    "tools.budget.ledger.tile_safe_days_left": "{days} días restantes, incluye facturas",
    "tools.budget.ledger.tile_proj_label": "Al ritmo actual, el mes termina",
    "tools.budget.ledger.tile_proj_over": "{amount} sobre el plan",
    "tools.budget.ledger.tile_proj_under": "{amount} bajo el plan",
    "tools.budget.ledger.tile_proj_needs_data": "necesita unos días más de datos",
    "tools.budget.ledger.is_bill_expander": "¿Qué categorías son facturas?",
    "tools.budget.ledger.is_bill_checkbox": "es una factura",
    "tools.budget.ledger.pace_chart_heading": "Ritmo este mes",
    "tools.budget.ledger.pace_actual": "Real",
    "tools.budget.ledger.pace_pace": "Ritmo",
    "tools.budget.ledger.pace_projection": "Proyección",
    "tools.budget.ledger.pace_plan_line": "Plan",
    "tools.budget.ledger.category_chart_heading": "Por categoría",
    "tools.budget.ledger.category_chart_no_data": "Aún no hay gastos registrados este mes.",
    "tools.budget.ledger.category_of_plan": "{spent} de {plan}",
    "tools.budget.ledger.category_over": "&#9650; {amount} sobre el plan",
    "tools.budget.ledger.category_no_plan": "sin plan",
    "tools.budget.ledger.bills_line": "{category} {spent} de {plan}",
    "tools.budget.ledger.insights_heading": "Últimos 6 meses",
    "tools.budget.ledger.insights_caption": "Comparado con tu plan actual.",
    "tools.budget.ledger.insights_no_data": "sin datos",
    "tools.budget.ledger.insights_so_far": "{month} (hasta ahora)",
    "tools.budget.ledger.insights_over_plan_tooltip": "sobre el plan",
    "tools.budget.ledger.insights_plan_line": "Plan",
    "tools.budget.ledger.import_expander": "Importar del banco",
    "tools.budget.ledger.import_uploader_label": "Sube un CSV de tu banco",
    "tools.budget.ledger.import_unrecognised": (
        "Este formato de archivo aún no se reconoce (se encontraron {cols} columnas)."
    ),
    "tools.budget.ledger.import_header_rows_read": "Filas leídas: {n}",
    "tools.budget.ledger.import_header_date_range": "Fechas: {from_} a {to_}",
    "tools.budget.ledger.import_header_already": "Ya importadas: {n}",
    "tools.budget.ledger.import_header_repayments": "Pagos de tarjeta: {n}",
    "tools.budget.ledger.import_header_needs_you": "Necesitan tu atención: {n}",
    "tools.budget.ledger.import_filter_all": "Todas las nuevas",
    "tools.budget.ledger.import_filter_needs_you": "Necesitan tu atención",
    "tools.budget.ledger.import_filter_suggested": "Sugeridas",
    "tools.budget.ledger.import_why_col": "Por qué",
    "tools.budget.ledger.import_needs_you_placeholder": "— necesita tu atención —",
    "tools.budget.ledger.import_repayment_note": "pago de tarjeta, no contado",
    "tools.budget.ledger.import_remember_rules": "Recordar mis cambios de categoría como reglas",
    "tools.budget.ledger.import_save_button": "Guardar {n} filas",
    "tools.budget.ledger.import_saved_toast": "Importado.",
    "tools.budget.ledger.import_possible_dup": "posible duplicado de una entrada manual",
    "common.month.1": "enero", "common.month.2": "febrero", "common.month.3": "marzo",
    "common.month.4": "abril", "common.month.5": "mayo", "common.month.6": "junio",
    "common.month.7": "julio", "common.month.8": "agosto", "common.month.9": "septiembre",
    "common.month.10": "octubre", "common.month.11": "noviembre", "common.month.12": "diciembre",

    "tools.debt_recycling.title": "Efectivo vs. Offset vs. Endeudarse",
    "tools.debt_recycling.subtitle": (
        "Tienes efectivo y una hipoteca. ¿Lo dejas en la cuenta offset, lo "
        "inviertes, pides un préstamo para invertir, o ambas cosas? Solo "
        "cálculos descritos — nunca una recomendación."
    ),
    "tools.debt_recycling.country_au": "\U0001F1E6\U0001F1FA Australia",
    "tools.debt_recycling.country_us": "\U0001F1FA\U0001F1F8 Estados Unidos",
    "tools.debt_recycling.inputs_kicker": "Tus números",
    "tools.debt_recycling.cash_label": "Efectivo disponible",
    "tools.debt_recycling.mortgage_rate_label": "Tasa de la hipoteca",
    "tools.debt_recycling.loan_rate_label": "Tasa del préstamo de inversión",
    "tools.debt_recycling.tax_rate_label": "Tasa marginal de impuestos",
    "tools.debt_recycling.tax_rate_medicare_note": (
        "Incluye el Medicare levy en esta cifra — p. ej. 32,5% + 2% "
        "Medicare = 34,5%."
    ),
    "tools.debt_recycling.horizon_label": "Horizonte (años)",
    "tools.debt_recycling.inv1_kicker": "Inversión 1",
    "tools.debt_recycling.inv2_kicker": "Inversión 2 (solo Escenario D)",
    "tools.debt_recycling.inv2_ghost_title": "Añadir una segunda inversión",
    "tools.debt_recycling.inv2_ghost_sub": "Habilita el Escenario D: pedir prestado E invertir el efectivo también",
    "tools.debt_recycling.inv2_ghost_button": "+ Añadir una segunda inversión",
    "tools.debt_recycling.income_pct_label": "Retorno por ingresos (rendimiento)",
    "tools.debt_recycling.growth_pct_label": "Retorno por crecimiento (capital)",
    "tools.debt_recycling.franked_pct_label": "% del ingreso totalmente franqueado",
    "tools.debt_recycling.ltcg_rate_label": "Tasa de ganancias de capital a largo plazo",
    "tools.debt_recycling.us_baseline_label": "Si el efectivo no se invierte ni se pide prestado contra él, va a:",
    "tools.debt_recycling.us_baseline_mortgage_extra": "Pago extra al principal de la hipoteca (libre de impuestos)",
    "tools.debt_recycling.us_baseline_hys": "Cuenta de ahorro de alto rendimiento (gravable)",
    "tools.debt_recycling.hys_rate_label": "Tasa de la cuenta de ahorro de alto rendimiento",
    "tools.debt_recycling.pick_index_caption": (
        "¿No sabes qué escribir? Elige el promedio histórico de un índice en lugar de adivinar."
    ),
    "tools.debt_recycling.pick_index_sp500": "\U0001F1FA\U0001F1F8 Historial del S&amp;P 500 (10%/año)",
    "tools.debt_recycling.pick_index_asx200": "\U0001F1E6\U0001F1FA Historial del ASX 200 (9%/año)",
    "tools.debt_recycling.pick_index_apply_inv1": "Usar para Inversión 1",
    "tools.debt_recycling.pick_index_apply_inv2": "Usar para Inversión 2",

    "tools.debt_recycling.scenario_a_name_offset": "Dejarlo en la cuenta offset",
    "tools.debt_recycling.scenario_a_name_mortgage_extra": "Pagos extra a la hipoteca",
    "tools.debt_recycling.scenario_a_name_hys": "Cuenta de ahorro de alto rendimiento",
    "tools.debt_recycling.scenario_b_name": "Invertir el efectivo directamente",
    "tools.debt_recycling.scenario_c_name_au": "Reciclaje de deuda (debt recycling)",
    "tools.debt_recycling.scenario_c_name_us": "Pedir prestado para invertir",
    "tools.debt_recycling.scenario_d_name": "Pedir prestado E invertir el efectivo también",
    "tools.debt_recycling.badge_guaranteed": "GARANTIZADO",
    "tools.debt_recycling.badge_market_risk": "RIESGO DE MERCADO",
    "tools.debt_recycling.badge_debt": "DEUDA",
    "tools.debt_recycling.badge_double_risk": "RIESGO DOBLE",
    "tools.debt_recycling.headline_label": "Ganancia después de impuestos en {years} años",
    "tools.debt_recycling.winner_pill": "\U0001F3C6 Mejor con estos números",
    "tools.debt_recycling.baseline_caption": "La base que toda opción debe superar.",
    "tools.debt_recycling.comp_tax_free_return": "Interés evitado (libre de impuestos)",
    "tools.debt_recycling.comp_taxable_return": "Retorno después de impuestos",
    "tools.debt_recycling.comp_investment_after_tax": "Inversión, después de impuestos",
    "tools.debt_recycling.comp_investment1_after_tax": "Inversión 1, después de impuestos",
    "tools.debt_recycling.comp_investment2_after_tax": "Inversión 2, después de impuestos",
    "tools.debt_recycling.comp_mortgage_interest_forgone": "Interés hipotecario perdido (informativo)",
    "tools.debt_recycling.comp_offset_benefit": "Beneficio del offset (el efectivo nunca sale)",
    "tools.debt_recycling.comp_loan_interest_after_tax": "Interés del préstamo, después de la deducción",
    "tools.debt_recycling.comp_net_vs_offset": "Neto vs. dejarlo en el offset",

    # Task 2 (16 Sep 2026) - ES drafts, not professionally reviewed; flag
    # in the report. Mirrors the EN block above key-for-key.
    "tools.debt_recycling.comp_income_breakdown_franked": (
        "— ingreso después de impuestos: **{amount}** ({years} años × {per_year}/año, {franking})"
    ),
    "tools.debt_recycling.comp_growth_breakdown_au": (
        "— crecimiento de capital después del descuento de CGT: **{amount}**"
    ),
    "tools.debt_recycling.comp_income_breakdown_us": (
        "— ingreso después de impuestos: **{amount}** ({years} años × {per_year}/año)"
    ),
    "tools.debt_recycling.comp_growth_breakdown_us": (
        "— crecimiento de capital después del impuesto a las ganancias de capital a largo plazo: **{amount}**"
    ),
    "tools.debt_recycling.franking_full": "totalmente franqueado",
    "tools.debt_recycling.franking_partial": "{pct}% franqueado",
    "tools.debt_recycling.franking_none": "sin franquear",
    "tools.debt_recycling.comp_offset_derivation": (
        "= {cash} × {rate}% (tu tasa hipotecaria) × {years} años, simple ⓘ"
    ),
    "tools.debt_recycling.comp_offset_derivation_hys": (
        "= {cash} × {rate}% × (1−{tax}%) × {years} años, simple ⓘ"
    ),
    "tools.debt_recycling.comp_loan_derivation": (
        "= {cash} × {rate}% × {years} años = {gross}, ×(1−{tax}%) deducible"
    ),
    "tools.debt_recycling.comp_mortgage_forgone_note": (
        "ya reflejado en «tu {net_label}» abajo — no se cuenta dos veces"
    ),

    "tools.debt_recycling.figures_add_up_title": "Cómo se suman estas cifras",
    "tools.debt_recycling.figures_add_up_offset": (
        "Offset = {cash} × {rate}% × {years} años = **{amount}**"
    ),
    "tools.debt_recycling.figures_add_up_invest": (
        "Inversión = {income} ingreso + {growth} crecimiento = **{amount}**"
    ),
    "tools.debt_recycling.figures_add_up_recycle": (
        "Reciclaje de deuda = {offset} + {invest} − {loan} = **{amount}**"
    ),
    "tools.debt_recycling.figures_add_up_borrow_invest": (
        "Pedir prestado+invertir = {inv1} + {inv2} − {loan} = **{amount}**"
    ),
    "tools.debt_recycling.figures_add_up_net_note": (
        "Neto vs. offset (cualquier tarjeta) = su cifra principal − {amount}"
    ),
    "tools.debt_recycling.figures_add_up_caption_au": (
        "Cada término anterior es la cifra en vivo de tus propios datos — el panel se actualiza "
        "mientras escribes. Los ingresos son el ingreso anual después de impuestos × años (se "
        "pagan, no se reinvierten); el crecimiento se compone y se grava con el descuento del 50% de "
        "CGT a tu tasa marginal; el interés del préstamo es solo interés, deducible a tu tasa marginal. "
        "Cálculos descritos a partir de los datos indicados — no es asesoramiento."
    ),
    "tools.debt_recycling.figures_add_up_caption_us": (
        "Cada término anterior es la cifra en vivo de tus propios datos — el panel se actualiza "
        "mientras escribes. Los ingresos son el ingreso anual después de impuestos × años (se "
        "pagan, no se reinvierten); el crecimiento se compone y se grava a tu tasa de ganancias de "
        "capital a largo plazo (sin descuento); el interés del préstamo es solo interés, deducible "
        "hasta el ingreso de inversión de ese año. Cálculos descritos a partir de los datos indicados "
        "— no es asesoramiento."
    ),

    "tools.debt_recycling.hurdles_kicker": "Dos umbrales, mostrados como números",
    "tools.debt_recycling.hurdle1_label": "Retorno antes de impuestos necesario para superar el offset",
    "tools.debt_recycling.hurdle2_label": "Retorno después de impuestos necesario para superar el préstamo",
    "tools.debt_recycling.hurdle_us_hys_label": "Retorno después de impuestos necesario para superar la cuenta de ahorro",
    "tools.debt_recycling.hurdle_note": (
        "Cifras simples y algo conservadoras — una posición real con "
        "franqueo/descuento suele superarlas un poco, nunca quedar por debajo."
    ),

    "tools.debt_recycling.split_title": "\U0001F3DA️ O divídelo — ¿cuánto se queda protegiendo la hipoteca?",
    "tools.debt_recycling.split_caption": (
        "El control deslizante es un dial de riesgo, no un optimizador — "
        "fija la cautela en lugar de adivinarla. Por encima del umbral, "
        "invertir más significa más ganancia esperada; no hay un punto "
        "medio mágico."
    ),
    "tools.debt_recycling.split_col_split": "División",
    "tools.debt_recycling.split_col_expected": "Ganancia esperada",
    "tools.debt_recycling.split_col_bad_decade": "Ganancia en década mala",
    "tools.debt_recycling.split_col_floor": "Piso garantizado",
    "tools.debt_recycling.pessimistic_rate_label": "Tasa de década mala (ingresos y crecimiento)",

    "tools.debt_recycling.visuals_kicker": "Míralo en acción",
    "tools.debt_recycling.race_chart_title": "\U0001F3C1 Gráfico de carrera",
    "tools.debt_recycling.race_chart_caption": "La posición después de impuestos de los cuatro escenarios, año a año.",
    "tools.debt_recycling.race_chart_pessimistic_toggle": "Recalcular con la tasa de década mala",
    "tools.debt_recycling.ranking_chart_title": "\U0001F3C6 Clasificación",
    "tools.debt_recycling.ranking_chart_caption": "Ganancia neta vs. dejarlo en el offset, con los números de hoy.",
    "tools.debt_recycling.breakeven_chart_title": "⚖️ Puntos de equilibrio",
    "tools.debt_recycling.breakeven_chart_caption": (
        "Resultado vs. retorno asumido — dónde las curvas de B/C/D cruzan "
        "la línea plana garantizada de A, marcado en tu propio retorno asumido."
    ),
    "tools.debt_recycling.waterfall_chart_title": "\U0001F4A7 Cascada",
    "tools.debt_recycling.waterfall_chart_caption": "Retorno bruto − impuesto − interés del préstamo + deducción = neto.",
    "tools.debt_recycling.waterfall_scenario_label": "Escenario",
    "tools.debt_recycling.waterfall_gross": "Retorno bruto",
    "tools.debt_recycling.waterfall_tax": "Impuesto",
    "tools.debt_recycling.waterfall_loan_interest": "Interés del préstamo",
    "tools.debt_recycling.waterfall_deduction": "Deducción",
    "tools.debt_recycling.waterfall_net": "Neto",

    "tools.debt_recycling.bottomline_title": "La conclusión",
    "tools.debt_recycling.bottomline_leader": (
        "Con estos números, **{leader}** queda por delante durante {years} "
        "años, por ${margin} después de impuestos."
    ),
    "tools.debt_recycling.bottomline_hurdle": (
        "Un retorno de inversión del {rate}% “supera a la hipoteca” "
        "de forma aislada, pero aún necesita superar el {hurdle}% antes de "
        "impuestos para que dejar el offset valga la pena una vez contado "
        "el impuesto."
    ),
    "tools.debt_recycling.bottomline_margin_thin": (
        "Ese margen es estrecho frente al riesgo adicional que se asume — "
        "un pequeño error en el retorno asumido podría invertir la clasificación."
    ),
    "tools.debt_recycling.bottomline_margin_wide": (
        "Ese margen es lo bastante amplio para resistir un error real en "
        "el retorno asumido, aunque el riesgo sigue siendo real, no cero."
    ),
    "tools.debt_recycling.bottomline_flip": (
        "Se revierte si: la inversión rinde menos que el retorno asumido, "
        "sube la tasa de la hipoteca o del préstamo, o hay que vender la "
        "posición antes del horizonte asumido aquí."
    ),
    "tools.debt_recycling.risk_chip_assumptions": "Asume que las tasas de hoy se mantienen — el offset es contractual, el retorno de la inversión no",
    "tools.debt_recycling.risk_chip_leverage": "C y D usan apalancamiento — D mantiene dos posiciones a la vez",
    "tools.debt_recycling.risk_chip_purpose_rules_au": "Aplican las reglas australianas de división y propósito del préstamo — estructura esto correctamente desde el primer día",
    "tools.debt_recycling.risk_chip_purpose_rules_us": "Las reglas de HELOC/margen en EE. UU. difieren de una hipoteca estándar — consulta los términos de tu prestamista",
    "tools.debt_recycling.risk_chip_not_advice": "No es una recomendación ni asesoramiento fiscal personal — confirma la estructura con tu contador antes de hacer nada",

    "tools.debt_recycling.simplifications_kicker": "ⓘ Simplificaciones usadas aquí",
    "tools.debt_recycling.simplifications_au": (
        "El franqueo asume una tasa de impuesto corporativo del 30%. El "
        "descuento del 50% en las ganancias de capital se aplica a todos "
        "los horizontes aquí (todos son de 5 años o más). El interés del "
        "préstamo es totalmente deducible, sin límite. Las dos cifras de "
        "umbral usan una aproximación de impuesto combinado única, no tu "
        "mezcla exacta de ingresos/crecimiento/franqueo."
    ),
    "tools.debt_recycling.simplifications_us": (
        "Sin franqueo. El crecimiento se grava con tu propia tasa de "
        "ganancias de capital a largo plazo, sin descuento. El interés del "
        "préstamo es deducible solo hasta el ingreso de inversión de ese "
        "mismo año, sin arrastre de ningún monto no usado. Las dos cifras "
        "de umbral usan una aproximación de impuesto combinado única, no "
        "tu mezcla exacta de ingresos/crecimiento."
    ),
    "tools.debt_recycling.save_button": "Guardar este escenario",
    "tools.debt_recycling.saved_note": "Guardado en tu cuenta — vuelve cuando quieras para continuar donde lo dejaste.",
    "tools.debt_recycling.save_confirm": "Escenario guardado.",

    # Part 42 (13 Sep 2026): 🏦 Proyector de super y jubilación, herramienta #4
    # (el Seguro está oculto del registro por ahora — ver el propio
    # comentario de TOOLS_REGISTRY en app.py). Solo AU en v1.
    "tools.super.title": "\U0001F3E6 Proyector de super y jubilación",
    "tools.super.subtitle": (
        "Proyecta tu saldo de super hasta la jubilación, con y sin aporte "
        "voluntario extra — la brecha impositiva, el tope concesional, y la "
        "diferencia entre ambos caminos. Solo cálculos descritos — nunca una "
        "recomendación."
    ),
    "tools.super.country_au": "\U0001F1E6\U0001F1FA Australia",
    "tools.super.country_us": "\U0001F1FA\U0001F1F8 Estados Unidos",
    "tools.super.us_placeholder": "Por ahora solo super australiano — una versión 401(k) está planificada.",
    "tools.super.inputs_kicker": "Tus números",
    "tools.super.age_label": "Tu edad",
    "tools.super.retirement_age_label": "Edad de jubilación",
    "tools.super.preservation_note": (
        "Tu edad de preservación — la edad mínima a la que generalmente puedes "
        "acceder a tu super — es 60. Este proyector no te impide ingresar una "
        "edad menor, pero no podrás retirar el saldo hasta esa edad."
    ),
    "tools.super.balance_label": "Saldo actual de super",
    "tools.super.salary_label": "Salario (antes de impuestos)",
    "tools.super.sacrifice_label": "Aporte voluntario extra ($/mes)",
    "tools.super.return_label": "Rendimiento asumido (%/año)",
    "tools.super.marginal_rate_label": "Tu tasa marginal de impuestos (%)",
    "tools.super.marginal_rate_help": "La tasa de tu tramo impositivo + 2% Medicare levy",
    "tools.super.chart_caption": "Saldo a los {age} años — de {balance_baseline} sin aporte extra a {balance_with_sacrifice} con él",
    "tools.super.delta_caption": "El aporte extra de {sacrifice}/mes vale ≈{delta} al jubilarte",
    "tools.super.label_baseline": "Solo empleador (SG)",
    "tools.super.label_with_sacrifice": "Con aporte extra",
    "tools.super.tax_wedge_caption": (
        "La brecha impositiva, en números: ese {sacrifice}/mes te cuesta "
        "≈{take_home} en efectivo disponible ({marginal:.0f}% marginal) pero "
        "llega como {super_landing} a tu super (15% de impuesto a las "
        "contribuciones) — una ventaja de ≈{head_start:.0f}% antes de "
        "cualquier retorno."
    ),
    "tools.super.cap_check_ok": "⚠ Verificación del tope concesional: usarías {used} del tope de {cap} ✓",
    "tools.super.cap_check_warn": "⚠ Verificación del tope concesional: usarías {used} — por encima del tope de {cap} por {excess}",
    "tools.super.div293_note": (
        "Tu salario combinado con las contribuciones concesionales (≈{combined}) "
        "supera el umbral de {threshold} de la División 293 — puede aplicar un "
        "15% de impuesto adicional; confirma con tu contador."
    ),
    "tools.super.nominal_note": "Todas las cifras están en dólares de hoy (nominales) — no ajustadas por inflación ni crecimiento salarial futuro.",
    "tools.super.not_advice": "Resultados de una calculadora a partir de tus datos — no es asesoramiento financiero; las reglas de super cambian.",
    "tools.super.save_button": "Guardar esta proyección",
    "tools.super.saved_note": "Guardado en tu cuenta — vuelve cuando quieras para continuar donde lo dejaste.",
    "tools.super.save_confirm": "Proyección guardada.",

    # Task (18 Sep 2026): 🏠 Propiedad vs 📈 S&P 500, herramienta #4.
    # ES DRAFT, not professionally reviewed (same convention as the rest
    # of this file's Spanish copy) - flagged for native review, same as
    # every other ES block in this module.
    "tools.property_vs_index.title": "🏠 Propiedad vs 📈 S&P 500",
    "tools.property_vs_index.subtitle": (
        "Compara comprar una propiedad de inversión con invertir el "
        "mismo efectivo en el S&P 500 — ambos después de impuestos, "
        "mismos supuestos, más el alquiler de equilibrio al que la "
        "propiedad se paga sola. Cálculos descritos a partir de tus "
        "datos — nunca una recomendación."
    ),
    "tools.property_vs_index.inputs_kicker": "Tus números",
    "tools.property_vs_index.cash_label": "Tu efectivo",
    "tools.property_vs_index.loan_label": "Préstamo (solo intereses)",
    "tools.property_vs_index.loan_rate_label": "Tasa del préstamo (%/año, IO)",
    "tools.property_vs_index.io_period_label": "Período de solo interés (años)",
    "tools.property_vs_index.loan_term_label": "Plazo del préstamo (años)",
    "tools.property_vs_index.loan_term_help": (
        "Estructura bancaria típica: un período de 5 años de solo "
        "interés, seguido de capital e interés durante el resto de un "
        "plazo de 30 años."
    ),
    "tools.property_vs_index.price_caption": (
        "Precio = tu efectivo + préstamo = {price}. Los costos de compra "
        "salen primero de tu efectivo — {cash} de efectivo compra una "
        "propiedad de {price}, pero solo {deposit} es depósito una vez "
        "pagados los costos de compra."
    ),
    "tools.property_vs_index.weekly_rent_label": "Alquiler semanal",
    "tools.property_vs_index.vacancy_weeks_label": "Vacancia (sem/año)",
    "tools.property_vs_index.holding_costs_label": "Costos de mantención ($/año)",
    "tools.property_vs_index.holding_costs_help": (
        "Mantenimiento + tasas + seguro + administración de la "
        "propiedad, un número anual."
    ),
    "tools.property_vs_index.property_growth_label": "Crecimiento de la propiedad (%/año)",
    # Commit A (20 Sep 2026): ver la nota equivalente en el bloque EN -
    # ganancia de capital y rendimiento por dividendos son ahora
    # entradas independientes y aditivas, no un total dividido en dos.
    "tools.property_vs_index.sp500_return_label": "Ganancia de capital (%/año)",
    "tools.property_vs_index.sp500_dividend_label": "Rendimiento por dividendos (%)",
    "tools.property_vs_index.total_return_caption": "Retorno total {total:.1f}%",
    # Commit B (20 Sep 2026): ver la nota equivalente en el bloque EN.
    "tools.property_vs_index.other_income_label": "Tu ingreso imponible (sin incluir esta inversión)",
    "tools.property_vs_index.other_income_help": (
        "Salario y cualquier otro ingreso imponible, ANTES de esta "
        "propiedad o posición en el índice - se usa para saber en qué "
        "tramo(s) impositivo(s) cae cada dólar de alquiler, deducción "
        "de intereses, dividendo o ganancia de capital."
    ),
    "tools.property_vs_index.marginal_rate_caption": (
        "Tasa marginal {rate:.0f}% ({bracket_rate:.0f}% + {medicare:.0f}% "
        "Medicare) · tasas {tax_year}"
    ),
    "tools.property_vs_index.negative_gearing_honesty_caption": (
        "Supone que la pérdida del alquiler es totalmente deducible "
        "contra tu otro ingreso en el año en que ocurre, según las tasas "
        "de residente 2026-27. Los resultados reales varían según tu "
        "estructura, otras deducciones y pérdidas arrastradas. La "
        "depreciación usa reglas simplificadas del ATO; usa el informe "
        "de tu quantity surveyor para las cifras reales."
    ),
    "tools.property_vs_index.years_label": "Años",
    "tools.property_vs_index.buy_costs_label": "Costos de compra ($)",
    "tools.property_vs_index.buy_costs_help": (
        "Impuesto de sello + legales — pagados de tu efectivo al "
        "comprar, nunca financiados."
    ),
    "tools.property_vs_index.property_type_label": "Tipo de propiedad",
    "tools.property_vs_index.property_type_option_new": "Construcción nueva",
    "tools.property_vs_index.property_type_option_established": "Establecida (construida después del 15 sep 1987)",
    "tools.property_vs_index.property_type_option_pre_1987": "Construida antes del 15 sep 1987",
    "tools.property_vs_index.building_cost_label": "Costo de construcción, excl. terreno ($)",
    "tools.property_vs_index.building_cost_help": (
        "De un informe de depreciación de un quantity surveyor. El "
        "terreno nunca es depreciable."
    ),
    "tools.property_vs_index.plant_value_label": "Valor de mobiliario y equipos nuevos ($)",
    "tools.property_vs_index.plant_value_help": (
        "Elementos como alfombras, electrodomésticos, persianas. Desde "
        "2017, no se puede reclamar depreciación de mobiliario de "
        "segunda mano en una propiedad establecida."
    ),
    "tools.property_vs_index.plant_value_caption": (
        "Valor decreciente al 20%/año, asumiendo una vida útil efectiva "
        "de 10 años."
    ),
    "tools.property_vs_index.plant_value_sale_caption": (
        "Al vender, se asume que el mobiliario y equipos se venden a su "
        "valor residual — no se modela un ajuste de saldo."
    ),
    "tools.property_vs_index.sell_costs_label": "Costos de venta (%)",
    "tools.property_vs_index.card_property_title": "🏠 Propiedad de inversión",
    "tools.property_vs_index.card_property_subtitle": "Apalancada · exposición de {price} · deuda",
    "tools.property_vs_index.card_index_title": "📈 S&P 500 con el mismo efectivo",
    "tools.property_vs_index.card_index_subtitle": "Sin deuda · líquido · exposición de {cash}",
    "tools.property_vs_index.winner_badge": "🏆 Adelante en estos números",
    "tools.property_vs_index.after_tax_position_label": "Posición después de impuestos a los {years} años",
    "tools.property_vs_index.line_growth_label": "Crecimiento de capital después de CGT:",
    "tools.property_vs_index.line_growth_sub": (
        "{price} → {future_price}; impuesto de {tax_amount} sobre una "
        "ganancia de {gain} — {rate:.0f}% efectivo después del "
        "descuento del 50%"
    ),
    "tools.property_vs_index.line_growth_cost_base_caption": (
        "La base de costo se reduce en {reduction} por depreciación "
        "del edificio — agrega {extra_cgt} de CGT en la venta."
    ),
    "tools.property_vs_index.rental_position_group_label": "Posición de alquiler · {years} años",
    "tools.property_vs_index.rental_rent_label": "Alquiler recibido",
    "tools.property_vs_index.rental_rent_sub": "{weekly_rent}/sem × {weeks} semanas hábiles/año",
    "tools.property_vs_index.rental_interest_label": "Interés del préstamo",
    "tools.property_vs_index.rental_holding_label": "Costos de mantención",
    "tools.property_vs_index.rental_net_loss_label": "Pérdida neta en efectivo · negative gearing",
    "tools.property_vs_index.rental_net_profit_label": "Ganancia neta en efectivo · positive gearing",
    "tools.property_vs_index.rental_depreciation_label": "Depreciación (no es efectivo, solo impuestos)",
    "tools.property_vs_index.rental_taxable_loss_label": "Pérdida imponible del alquiler",
    "tools.property_vs_index.rental_taxable_profit_label": "Ganancia imponible del alquiler",
    "tools.property_vs_index.rental_tax_refund_label": "Impuesto reembolsado por la pérdida",
    "tools.property_vs_index.rental_tax_bill_label": "Impuesto a pagar por la ganancia",
    "tools.property_vs_index.rental_stacking_caption": (
        "El alquiler, el interés y los costos de mantención se gravan "
        "primero cada año; en el año de venta la ganancia de capital se "
        "suma después de eso, no al revés — así que este reembolso "
        "refleja tu ingreso antes de la venta, todos los años incluido "
        "el último."
    ),
    "tools.property_vs_index.rental_net_cost_label": "Costo neto de mantener, después del reembolso",
    "tools.property_vs_index.rental_net_profit_after_tax_label": "Ganancia neta de mantener, después de impuestos",
    "tools.property_vs_index.trend_easing": "bajando a",
    "tools.property_vs_index.trend_rising": "subiendo a",
    "tools.property_vs_index.trend_flat": "manteniéndose en",
    "tools.property_vs_index.rental_weekly_cost_caption": (
        "Te cuesta {after1}/sem en el año 1 después del reembolso "
        "(antes del reembolso: {before1}/sem) — {trend} {afterN}/sem "
        "para el año {years}."
    ),
    "tools.property_vs_index.rental_weekly_profit_caption": (
        "Te paga {after1}/sem en el año 1 después de impuestos (antes "
        "de impuestos: {before1}/sem) — {trend} {afterN}/sem para el "
        "año {years}."
    ),
    "tools.property_vs_index.year_by_year_expander_label": "Posición de alquiler año por año",
    "tools.property_vs_index.table_col_year": "Año",
    "tools.property_vs_index.table_col_rent": "Alquiler",
    "tools.property_vs_index.table_col_interest": "Interés",
    "tools.property_vs_index.table_col_holding": "Mantención",
    "tools.property_vs_index.table_col_depreciation": "Depreciación",
    "tools.property_vs_index.table_col_net_position": "Posición neta",
    "tools.property_vs_index.table_col_tax": "Reembolso/pago de impuesto",
    "tools.property_vs_index.table_col_out_of_pocket": "De tu bolsillo",
    "tools.property_vs_index.table_col_cost_base": "Base de costo",
    "tools.property_vs_index.table_totals_row_label": "Total",
    "tools.property_vs_index.table_turns_positive_caption": "Se vuelve positivo en el año {year}.",
    "tools.property_vs_index.table_stays_negative_caption": (
        "Se mantiene con negative gearing durante los {years} años completos con estos números."
    ),
    "tools.property_vs_index.line_index_growth_label": "Crecimiento después de CGT:",
    "tools.property_vs_index.line_index_growth_sub": (
        "{cash} creciendo al {rate:.1f}% de crecimiento de precio; "
        "impuesto de {tax_amount} sobre una ganancia de {gain} — "
        "{tax_rate:.0f}% efectivo después del descuento del 50%"
    ),
    "tools.property_vs_index.line_index_dividends_label": "Dividendos después de impuestos:",
    "tools.property_vs_index.line_index_dividends_sub": (
        "{yield_pct:.1f}% de rendimiento sobre un saldo creciente, "
        "gravado una vez al {tax:.0f}%, pagado cada año"
    ),
    "tools.property_vs_index.break_even_label": "Alquiler de equilibrio",
    "tools.property_vs_index.break_even_caption": (
        "Tu alquiler de {rent}/sem cubre el {coverage:.0f}% de la cuenta "
        "anual en efectivo de la propiedad (interés + costos de "
        "mantención, sobre las {weeks} semanas en que realmente cobras "
        "alquiler)."
    ),
    "tools.property_vs_index.shortfall_below": "Te cuesta ~{amount}/sem después de impuestos, bajo el equilibrio",
    "tools.property_vs_index.shortfall_above": "Se paga sola — ~{amount}/sem a tu favor después de impuestos, sobre el equilibrio",
    "tools.property_vs_index.shortfall_at": "Justo en el equilibrio — la propiedad cubre sus propios costos en efectivo",
    "tools.property_vs_index.weekly_cash_cost_phrase": "Te cuesta ~{amount}/sem después de impuestos",
    "tools.property_vs_index.weekly_cash_surplus_phrase": "Se paga sola — ~{amount}/sem a tu favor después de impuestos",
    "tools.property_vs_index.weekly_cash_even_phrase": "Justo en el equilibrio",
    "tools.property_vs_index.weekly_cash_two_phase": (
        "{io_phrase} durante los años de solo interés → {pi_phrase} "
        "cuando empieza el P&I (de los cuales {principal}/sem es "
        "capital — esa parte genera patrimonio, no es un costo)"
    ),
    "tools.property_vs_index.chart_crossover_label": "cruce · año {year}",
    "tools.property_vs_index.chart_no_crossover": "Un lado va adelante los {years} años completos con estos números",
    "tools.property_vs_index.chart_property_label": "🏠 propiedad",
    "tools.property_vs_index.chart_index_label": "📈 S&P 500",
    "tools.property_vs_index.chart_caption": (
        "Ambas posiciones después de impuestos si se vendiera ese año — "
        "el año de cruce es donde el apalancamiento alcanza (o no)."
    ),
    "tools.property_vs_index.honest_caption": (
        "La ventaja de la propiedad aquí es el apalancamiento — {price} "
        "trabajando frente a {cash}. Con las mismas tasas de crecimiento "
        "sin el préstamo, el S&P 500 gana — y el apalancamiento también "
        "multiplica las pérdidas si bajan los precios."
    ),
    "tools.property_vs_index.not_advice": "Cálculos descritos a partir de tus datos — no es asesoramiento fiscal ni financiero.",
    "tools.property_vs_index.save_button": "Guardar este escenario",
    "tools.property_vs_index.saved_note": "Guardado en tu cuenta — vuelve cuando quieras para continuar donde lo dejaste.",
    "tools.property_vs_index.save_confirm": "Escenario guardado.",

    # Mega-batch Part 19: ⚡ Revisión de facturas de servicios (herramienta #2).
    "tools.utilities.title": "⚡ Revisión de facturas de servicios",
    "tools.utilities.subtitle": "Escanea o escribe una factura — mira si estás en la tarifa más barata disponible, y cuánto podría valer el cambio si lo inviertes.",
    "tools.utilities.trial_note": "Tu primera revisión es gratis.",
    "tools.utilities.checks_left_month": "Te quedan {used} de {cap} revisiones este mes.",
    "tools.utilities.unlimited_owner": "Revisiones ilimitadas en tu cuenta.",
    "tools.utilities.blocked_trial_used_paywall_off": "Ya usaste tu revisión gratuita — los planes de pago abren pronto.",
    "tools.utilities.blocked_needs_subscription": "Ya usaste tu revisión gratuita. Una suscripción activa desbloquea {cap} revisiones al mes.",
    "tools.utilities.blocked_monthly_cap": "Ya usaste tus {cap} revisiones este mes — se renuevan el mes que viene.",
    "tools.utilities.subscribe_button": "Suscribirme",
    "tools.utilities.input_mode_upload": "\U0001F4F7 Subir foto/PDF",
    "tools.utilities.input_mode_manual": "✍️ Escribirlo manualmente",
    "tools.utilities.upload_label": "Arrastra tu factura (foto o PDF, primeras 3 páginas)",
    "tools.utilities.upload_button": "Leer esta factura",
    "tools.utilities.upload_privacy_note": "La imagen se lee una vez en memoria y nunca se guarda — solo se conservan los números de abajo.",
    "tools.utilities.extracting_spinner": "Leyendo tu factura…",
    "tools.utilities.extraction_failed": "No pudimos leer esta factura — prueba con una foto más clara, o escribe los campos de abajo manualmente.",
    "tools.utilities.review_title": "Lo que leímos — verifica esto",
    "tools.utilities.fuel_label": "Tipo de servicio",
    "tools.utilities.fuel_electricity": "⚡ Electricidad",
    "tools.utilities.fuel_gas": "\U0001F525 Gas",
    "tools.utilities.fuel_water": "\U0001F4A7 Agua",
    "tools.utilities.fuel_other": "\U0001F310 Internet / móvil / otro",
    "tools.utilities.postcode_label": "Código postal",
    "tools.utilities.state_label": "Estado/Provincia",
    "tools.utilities.retailer_label": "Proveedor",
    "tools.utilities.plan_name_label": "Nombre del plan",
    "tools.utilities.billing_days_label": "Período de facturación (días)",
    "tools.utilities.usage_label": "Consumo este período (kWh)",
    "tools.utilities.controlled_load_label": "Carga controlada este período (kWh, si aplica)",
    "tools.utilities.total_amount_label": "Monto total a pagar ($)",
    "tools.utilities.household_size_label": "Personas en el hogar",
    "tools.utilities.compare_button": "Comparar",
    "tools.utilities.result_title": "Tu resultado",
    "tools.utilities.rank_line": "Tu plan ocupa el puesto {rank} de {total} para tu consumo.",
    "tools.utilities.cheapest_plan_line": "Más barato disponible: {retailer} — {plan_name}, unos ${amount}/año.",
    "tools.utilities.you_are_cheapest": "Ya estás en el plan más barato que encontramos para tu consumo.",
    "tools.utilities.potential_saving": "Ahorro potencial",
    "tools.utilities.your_bill_label": "Tu factura, anualizada",
    "tools.utilities.saving_per_year": "${amount}/año",
    "tools.utilities.confirm_link": "Confirma en Energy Made Easy antes de cambiar →",
    "tools.utilities.tou_blended_note": "Las tarifas por horario de este plan se muestran como un promedio combinado — tu ahorro real puede variar según cuándo uses electricidad.",
    "tools.utilities.conditional_discount_note": "Mostrado al precio incondicional (sin descuento) — algunos planes ofrecen un descuento adicional bajo condiciones como pago puntual o débito automático.",
    "tools.utilities.solar_note": "Los créditos por energía solar exportada no están incluidos en esta comparación — dependen de tu propia exportación, no del plan con el que te comparamos.",
    "tools.utilities.aer_unavailable": "La comparación automática de planes no está disponible en este momento — compara planes tú mismo en energymadeeasy.gov.au.",
    "tools.utilities.badge_switch": "⚠ Podrías ahorrar",
    "tools.utilities.badge_cheapest": "✓ MÁS BARATO",
    "tools.utilities.badge_benchmark": "ℹ REFERENCIA",
    "tools.utilities.benchmark_water_title": "Cómo se compara tu consumo de agua",
    "tools.utilities.benchmark_water_note": "El agua es un servicio monopólico — no hay plan al que cambiarse. Esto compara tu consumo con un hogar típico de tu tamaño.",
    "tools.utilities.benchmark_us_title": "Cómo se compara tu tarifa",
    "tools.utilities.benchmark_us_note": "Comparado con la tarifa promedio publicada del estado — no todos los mercados de electricidad/gas en EE. UU. permiten cambiar de proveedor.",
    "tools.utilities.benchmark_manual_title": "Cómo se compara tu factura",
    "tools.utilities.benchmark_manual_note": "Comparado con una oferta típica para este servicio — no es un escaneo de mercado en vivo.",
    "tools.utilities.gap_more": "Unos ${amount}/año más que lo típico.",
    "tools.utilities.gap_less": "Unos ${amount}/año menos que lo típico — muy bien.",
    "tools.utilities.state_comparator_link": "Consulta el comparador oficial de tu estado →",
    "tools.utilities.projection_intro": "Si cambiaras e invirtieras el ahorro…",
    "tools.utilities.save_button": "Guardar esta revisión",
    "tools.utilities.save_confirm": "Guardado.",
    "tools.utilities.rescan_button": "Volver a escanear esta factura",
    "tools.utilities.dashboard_title": "Tus facturas de servicios",
    "tools.utilities.dashboard_card_total": "Servicios del hogar",
    "tools.utilities.dashboard_card_saving": "Ahorro potencial/año",
    "tools.utilities.dashboard_card_cheapest": "Ya en el más barato",
    "tools.utilities.dashboard_card_cheapest_value": "{cheapest} de {comparable}",
    "tools.utilities.dashboard_card_projection": "Ahorro combinado invertido a 10 años",
    "tools.utilities.dashboard_add_button": "＋ Escanear otra factura",
    "tools.utilities.dashboard_row_saving": "${amount}/año",
    "tools.utilities.dashboard_row_was": "era ${amount} el año pasado",
    "tools.utilities.dashboard_empty": "Aún no has revisado ninguna factura.",
    "tools.utilities.history_title": "Historial",
    "tools.utilities.back_to_dashboard": "← Todas las facturas",
    "tools.utilities.simplifications_title": "Simplificaciones usadas aquí",
    "tools.utilities.simplifications_body": (
        "Los proveedores comparados son una lista curada de los principales, "
        "no todos los del mercado. Los planes por horario se muestran como "
        "una tarifa promedio combinada. La disponibilidad de los planes se "
        "muestra como \"generalmente disponible\" y no se verifica contra tu "
        "dirección exacta. Las tarifas de referencia de EE. UU. son "
        "promedios estatales publicados, actualizados periódicamente y no "
        "en vivo. Nada de esto es asesoría personal — confirma siempre en "
        "el sitio del proveedor o del regulador antes de cambiar."
    ),
    "tools.utilities.disclaimer": "Cálculos descritos a partir de datos públicos — no es un consejo para cambiar, ni asesoría financiera personal.",
    "tools.utilities.admin_typical_deals_title": "Tarifas típicas de referencia (admin)",
    "tools.utilities.admin_typical_deals_note": "Cifras de referencia editables para servicios de entrada manual (internet, móvil) mostradas a los visitantes como ℹ REFERENCIA.",

    "tools.bills_dashboard.title": "Tus facturas",
    "tools.bills_dashboard.card_total": "Total de facturas / año",
    "tools.bills_dashboard.card_saving": "Ahorro potencial/año",
    "tools.bills_dashboard.card_cheapest": "Ya en la más barata",
    "tools.bills_dashboard.card_cheapest_value": "{cheapest} de {comparable}",
    "tools.bills_dashboard.card_projection": "Ahorro combinado invertido a 10 años",
    "tools.bills_dashboard.row_saving": "${amount}/año",
    "tools.bills_dashboard.row_was": "era ${amount} el año pasado",
    "tools.bills_dashboard.empty": "Aún no has revisado ninguna factura.",

    "tools.insurance.title": "🛡️ Revisión de seguros",
    "tools.insurance.subtitle": (
        "Escanea o escribe un aviso de renovación — salud, auto, hogar y contenidos, o CTP — y "
        "mira si estás pagando más de lo necesario, y cuánto podría valer el ahorro invertido."
    ),
    "tools.insurance.trial_note": "Tu primera revisión es gratis — compartida con la revisión de facturas de servicios (una revisión gratis entre ambas herramientas).",
    "tools.insurance.checks_left_month": "Te quedan {used} de {cap} revisiones este mes (compartidas con la revisión de facturas de servicios).",
    "tools.insurance.unlimited_owner": "Revisiones ilimitadas en tu cuenta.",
    "tools.insurance.blocked_trial_used_paywall_off": "Tu revisión gratis está usada — los planes de pago abren pronto.",
    "tools.insurance.blocked_needs_subscription": "Ya usaste tu revisión gratis. Una suscripción activa desbloquea {cap} revisiones al mes, compartidas entre Servicios y Seguros.",
    "tools.insurance.blocked_monthly_cap": "Usaste tus {cap} revisiones de este mes entre Servicios y Seguros — se renuevan el próximo mes.",
    "tools.insurance.subscribe_button": "Suscribirme",
    "tools.insurance.input_mode_upload": "\U0001F4F7 Subir una foto/PDF",
    "tools.insurance.input_mode_manual": "✍️ Escribirlo manualmente",
    "tools.insurance.upload_label": "Arrastra tu aviso de renovación/póliza (foto o PDF, primeras 3 páginas)",
    "tools.insurance.upload_button": "Leer este aviso",
    "tools.insurance.upload_privacy_note": (
        "La imagen se lee una vez en memoria y nunca se guarda — nunca conservamos nombres, "
        "direcciones, números de póliza, patente del vehículo ni datos de salud, solo los "
        "números de abajo."
    ),
    "tools.insurance.extracting_spinner": "Leyendo tu aviso…",
    "tools.insurance.extraction_failed": "No pudimos leer este aviso — prueba con una foto más clara, o ingresa los campos manualmente.",
    "tools.insurance.review_title": "Lo que leímos — revísalo",
    "tools.insurance.policy_type_label": "Tipo de póliza",
    "tools.insurance.policy_health": "🇦🇺 Salud",
    "tools.insurance.policy_car": "\U0001F697 Auto",
    "tools.insurance.policy_home": "\U0001F3E0 Hogar y contenidos",
    "tools.insurance.policy_ctp": "CTP (seguro obligatorio)",
    "tools.insurance.policy_car_short": "Auto",
    "tools.insurance.policy_home_short": "Hogar",
    "tools.insurance.policy_ctp_short": "CTP",
    "tools.insurance.state_label": "Estado",
    "tools.insurance.premium_amount_label": "Monto de la prima ($)",
    "tools.insurance.premium_period_label": "Facturado por",
    "tools.insurance.period_year": "Año",
    "tools.insurance.period_month": "Mes",
    "tools.insurance.period_fortnight": "Quincena",
    "tools.insurance.period_week": "Semana",
    "tools.insurance.excess_label": "Deducible ($, si se muestra)",
    "tools.insurance.tier_label": "Nivel",
    "tools.insurance.tier_gold": "Oro",
    "tools.insurance.tier_silver": "Plata",
    "tools.insurance.tier_bronze": "Bronce",
    "tools.insurance.tier_basic": "Básico",
    "tools.insurance.coverage_label": "Cobertura",
    "tools.insurance.coverage_single": "Individual",
    "tools.insurance.coverage_couple": "Pareja",
    "tools.insurance.coverage_family": "Familia",
    "tools.insurance.coverage_single_parent": "Monoparental",
    "tools.insurance.cover_type_label": "Tipo de cobertura",
    "tools.insurance.cover_type_comprehensive": "Todo riesgo",
    "tools.insurance.cover_type_third_party": "Terceros",
    "tools.insurance.vehicle_value_basis_label": "Base del valor del vehículo",
    "tools.insurance.vehicle_value_basis_agreed": "Valor acordado",
    "tools.insurance.vehicle_value_basis_market": "Valor de mercado",
    "tools.insurance.sum_insured_building_label": "Suma asegurada — edificio ($)",
    "tools.insurance.sum_insured_contents_label": "Suma asegurada — contenidos ($)",
    "tools.insurance.compare_button": "Comparar",
    "tools.insurance.save_button": "Guardar esta revisión",
    "tools.insurance.save_confirm": "Guardado.",
    "tools.insurance.disclaimer": (
        "Cálculos descritos a partir de datos públicos — nunca un consejo para cambiar de "
        "aseguradora, ni asesoría de salud o cobertura."
    ),
    "tools.insurance.projection_intro": "Si cambiaras (o cerraras la brecha) e invirtieras el ahorro…",
    "tools.insurance.rescan_button": "Volver a escanear esta póliza",
    "tools.insurance.back_to_dashboard": "← Todas las facturas",
    "tools.insurance.history_title": "Historial",
    "tools.insurance.dashboard_add_button": "＋ Revisar otra póliza",
    "tools.insurance.health_missing_fields": "Necesitamos tu nivel, cobertura y estado para comparar — revisa esos campos arriba.",
    "tools.insurance.health_unavailable": "La comparación automática de pólizas no está disponible por ahora — compara pólizas tú mismo en privatehealth.gov.au.",
    "tools.insurance.health_result_title": "Tu resultado",
    "tools.insurance.rank_line": "Tu póliza queda {rank} de {total} para el mismo nivel, cobertura y estado.",
    "tools.insurance.you_are_cheapest": "Ya estás en la póliza comparable más barata que encontramos.",
    "tools.insurance.cheapest_policy_line": "Más barata comparable: {insurer} — {product_name}, unos ${amount}/año.",
    "tools.insurance.potential_saving": "Ahorro potencial",
    "tools.insurance.your_premium_label": "Tu prima, anualizada",
    "tools.insurance.rebate_lhc_caveat": "Tu propio nivel de reembolso y cualquier recargo de Lifetime Health Cover no están incluidos aquí — cambian tu costo real de bolsillo.",
    "tools.insurance.confirm_link": "Confirma en privatehealth.gov.au antes de cambiar →",
    "tools.insurance.benchmark_title": "Cómo se compara tu prima",
    "tools.insurance.benchmark_note": "Las cotizaciones de auto, hogar y CTP son individualizadas — no hay un plan público con el que compararlas. Esto compara tu prima con una prima típica para este tipo de póliza y estado.",
    "tools.insurance.gap_more": "Unos ${amount}/año más de lo típico.",
    "tools.insurance.gap_less": "Unos ${amount}/año menos de lo típico — bien.",
    "tools.insurance.benchmark_missing_admin": "Todavía no hay una prima típica configurada para {policy_state} — agrega una en Tarifas típicas de prima, más abajo.",
    "tools.insurance.benchmark_missing_visitor": "Todavía no hay una referencia de prima típica disponible para este tipo de póliza.",
    "tools.insurance.creep_line": "Tu prima subió {premium_pct}% desde tu última revisión guardada.",
    "tools.insurance.creep_line_with_sum_insured": "Tu prima subió {premium_pct}% — la suma asegurada subió {sum_pct}%.",
    "tools.insurance.creep_unlock_hint": "Escanea también el aviso del año pasado para ver cuánto ha subido tu prima en cada renovación.",
    "tools.insurance.excess_vs_premium_note": "Un deducible más alto suele significar una prima más baja, y viceversa — un dato objetivo, no una recomendación en ningún sentido.",
    "tools.insurance.moneysmart_link": "Las aseguradoras cobran de más por lealtad — pedir una nueva cotización en la renovación es gratis. Ver las guías de seguros de Moneysmart →",
    "tools.insurance.badge_switch": "⚠ Encontramos una póliza comparable más barata",
    "tools.insurance.badge_cheapest": "✓ Se ve competitiva",
    "tools.insurance.badge_benchmark": "ℹ REFERENCIA",
    "tools.insurance.admin_typical_premiums_title": "Tarifas típicas de prima (admin)",
    "tools.insurance.admin_typical_premiums_note": "Cifras de referencia editables por tipo de póliza y estado, mostradas a los visitantes como ℹ REFERENCIA en revisiones de auto/hogar/CTP.",

    "home.hiw.kicker": "CÓMO FUNCIONA",
    "home.hiw.h2_factual": "Busca. Calcula. Inspecciona.",
    "home.hiw.h2_signal": "Busca. Puntúa. Decide.",
    "home.hiw.step1_title": "Escribe cualquier ticker",
    "home.hiw.step1_desc": (
        "ASX (CSL.AX) o EE. UU. (AAPL). Los datos en vivo se obtienen al "
        "instante &mdash; precios, flujos de caja, noticias, tendencias "
        "de búsqueda, conversación social."
    ),
    "home.hiw.step2_title_factual": "Obtén un cálculo transparente",
    "home.hiw.step2_desc_factual": (
        "El Value Score combina el cálculo de calidad, el MOS (la "
        "diferencia entre precio y valor intrínseco), psicología y "
        "descubrimiento &mdash; la misma aritmética cada vez, con cada "
        "dato mostrado."
    ),
    "home.hiw.step2_title_signal": "Obtén un puntaje honesto",
    "home.hiw.step2_desc_signal": (
        "El Long Score combina la calidad del negocio, el margen de "
        "seguridad, la psicología de la multitud y la atención del "
        "mercado &mdash; las mismas matemáticas de value investing cada "
        "vez, con cada dato mostrado."
    ),
    "home.hiw.step3_title_factual": "Ve el valor Y la psicología",
    "home.hiw.step3_desc_factual": (
        "Dos cálculos separados, nunca mezclados: lo que el modelo "
        "calcula a partir de los propios flujos de caja del negocio, y lo "
        "que la multitud ha estado haciendo con el precio &mdash; ambos "
        "expresados como números, uno junto al otro."
    ),
    "home.hiw.step3_title_signal": "Ve el valor Y el momento de entrada",
    "home.hiw.step3_desc_signal": (
        "Dos veredictos separados, nunca mezclados: ¿es este un buen "
        "negocio para <em>poseer</em>, y es ahora mismo una <em>entrada</em> "
        "sensata? Una gran empresa todavía puede ser una mala compra hoy."
    ),
    "home.hiw.honesty": (
        "<b>La regla de la bandera roja:</b> cuando un número se apoya en "
        "un valor por defecto o un promedio porque no había datos reales "
        "disponibles, se muestra en rojo. Una estimación nunca se "
        "presenta como un hecho &mdash; siempre sabes qué números están "
        "calculados y cuáles son supuestos."
    ),

    "home.results_day.kicker": "DÍA DE RESULTADOS",
    "home.results_day.h2": "Reportado esta semana",
    "home.results_day.col_ticker": "Ticker",
    "home.results_day.col_reported": "Reportado",
    "home.results_day.col_value_now": "Value Score ahora",
    "home.results_day.col_vs_before": "vs antes",
    "home.results_day.caption": (
        "Tickers que reportaron resultados en los últimos 7 días, con un "
        "reanálisis antes/después calculado - abre la página Deep Dive de "
        "un ticker para la comparación completa y qué cambió."
    ),

    "home.results_calendar.kicker": "CALENDARIO DE RESULTADOS",
    "home.results_calendar.h2": "Reporta esta semana",
    "home.results_calendar.col_ticker": "Ticker",
    "home.results_calendar.col_date": "Fecha",
    "home.results_calendar.col_status": "Estado",
    "home.results_calendar.status_reported": "&#10003; reportado",
    "home.results_calendar.status_expected": "~ esperado",
    "home.results_calendar.caption": (
        "Fechas del proveedor de datos; las fechas confirmadas se marcan "
        "✓, las estimadas ~. "
    ),
    "home.results_calendar.caption_mine": "Tus propios tickers - ",
    "home.results_calendar.caption_link": "[Calendario completo de resultados →](/results-calendar)",

    "home.compounder.kicker": "INVESTIGACIÓN RATIONAL COMPOUNDER",
    "home.compounder.h2": "Cubierto en profundidad hoy",
    "home.compounder.secsub": (
        "Se agregan nuevas empresas a medida que se completa la "
        "investigación &mdash; cada una toma semanas, no minutos."
    ),
    "home.compounder.sections_label": "Secciones de investigación",
    "home.compounder.verdict_label": "Veredicto escrito",
    "home.compounder.request_title": "¿Qué acción debería investigarse a continuación?",
    "home.compounder.request_cta": "Dínoslo con Feedback &rarr;",

    "home.blog.kicker": "DEL BLOG",
    "home.blog.h2": "Últimas notas de investigación",
    "home.blog.secsub": "El razonamiento detrás de los números, explicado en detalle &mdash; ",
    "home.blog.all_posts": "todas las publicaciones &rarr;",
    "home.blog.min_read": "min de lectura",

    "home.cta.title": "Todo es gratis.",
    "home.cta.desc": (
        "Inicia sesión (arriba a la izquierda) para armar una lista de "
        "seguimiento de cada ticker que revises y recibir el resumen "
        "semanal de {digest_word}."
    ),
    "home.cta.digest_watchlist": "lista de seguimiento",
    "home.cta.digest_signal": "señales",

    "home.what_you_get.tag": "LO QUE OBTIENES",
    "home.what_you_get.intro": "Cada búsqueda responde tres preguntas:",
    "home.what_you_get.q1_factual": "¿Cuál es el valor intrínseco?",
    "home.what_you_get.a1_factual": "mostrado junto al precio de hoy con el MOS indicado como porcentaje",
    "home.what_you_get.q1_signal": "¿Cuánto vale?",
    "home.what_you_get.a1_signal": "más el margen de seguridad frente al precio de hoy",
    "home.what_you_get.dcf_lead": "Un DCF en vivo con una tasa de descuento por acción,",
    "home.what_you_get.q2": "¿Es un buen negocio?",
    "home.what_you_get.a2": "Un Quality Score de 0 a 100 a partir de pruebas de rentabilidad y balance.",
    "home.what_you_get.q3_factual": "¿Qué está haciendo la multitud?",
    "home.what_you_get.a3_factual": (
        "Lecturas de psicología y descubrimiento - distancia a máximos "
        "recientes, volumen, atención de búsqueda y noticias - "
        "expresadas como números."
    ),
    "home.what_you_get.q3_signal": "¿Es ahora una entrada sensata?",
    "home.what_you_get.a3_signal": (
        "Psicología de la multitud y una zona de entrada técnica &mdash; "
        "mantenidas separadas de la pregunta de propiedad."
    ),
    "home.featured.open_deep_dive": "Abrir el Deep Dive completo de {ticker} →",
    "home.featured.rule_au": "La selección de hoy: el Puntaje Value más alto en los escaneos australianos de anoche.",
    "home.featured.rule_us": "La selección de hoy: el Puntaje Value más alto en los escaneos estadounidenses de anoche.",

    "home.mood.market_mood": "ÁNIMO DE MERCADO {country}",
    "home.mood.live_reading": "lectura en vivo del tono de las noticias",
    "home.mood.hopeful": "Esperanzado",
    "home.mood.neutral": "Neutral",
    "home.mood.anxious": "Ansioso",
    "home.mood.today": "hoy",

    "chips.try_one": "Prueba uno:",
    "chips.did_you_mean": "¿Quisiste decir:",

    "nl.title": "\U0001F50E Describe lo que buscas",
    "nl.caption": (
        "En lenguaje sencillo, p. ej. “acciones tecnológicas baratas de "
        "la ASX” o “small caps de EE. UU. en salud” - traducido a los "
        "propios filtros de país/universo/sector del Escáner, que "
        "siempre se muestran antes de ejecutar los resultados para que "
        "veas (y cambies) exactamente lo que se aplicó."
    ),
    "nl.signin_prompt": "Inicia sesión (arriba a la izquierda) para probar el filtrado en lenguaje natural.",
    "nl.input_aria": "Describe un filtro",
    "nl.input_placeholder": "p. ej. compounders de calidad baratos en minería australiana",
    "nl.button": "Filtrar",
    "nl.warn_empty": "Escribe primero lo que buscas.",
    "nl.reading": "Leyendo tu solicitud...",

    "dd.data_as_of": "Datos al {date} (último cierre diario disponible).",

    # Part 34.6 (11 Sep 2026): reworded to match the EN key's own change -
    # see that key's comment in the EN dict for why.
    "scanner.change_expander": "Explorar por país y filtrar por sector",
    "scanner.change_instruction": (
        "Marca uno o más países, luego elige un único universo para "
        "escanear - cada universo se escanea de forma totalmente "
        "independiente (ASX 200 y ASX 300 nunca se combinan, y tampoco "
        "ninguno de los universos de EE. UU.)."
    ),
    "scanner.country_au": "Australia",
    "scanner.country_us": "EE. UU.",
    "scanner.country_uk": "Reino Unido",
    "scanner.country_ca": "Canadá",
    "scanner.country_jp": "Japón",
    "scanner.universe_label": "Universo",
    "scanner.pick_country_info": "Marca al menos un país arriba para elegir un universo que escanear.",
    "scanner.run_scan_button": "Ejecutar escaneo",
    "scanner.resolving_spinner": "Resolviendo universo...",
    "scanner.no_stocks_warning": "Ninguna acción coincidió con este universo/sector - prueba otra selección.",
    "scanner.empty_message": "Elige un país, universo y (opcionalmente) un sector arriba, luego haz clic en Ejecutar escaneo.",
    "scanner.pills_label": "Universos populares",
    "scanner.sort_by_label": "Ordenar por",
    "scanner.sort_mos": "MOS",
    "scanner.sort_quality": "Calidad",
    "scanner.sort_moat": "Foso",
    "scanner.sort_price": "Precio",
    "scanner.rank_col": "#",
    "scanner.scan_of": "escaneo del {when}",
    "scanner.scan_of_repriced": "escaneo de fundamentales del {scan_when} · precios actualizados el {price_when}",
    "scanner.row_cap_note": "mostrando los primeros {cap} de {total} por puntaje de valor - usa los filtros para acotar",
    "scanner.picker_band_australia": "AUSTRALIA",
    "scanner.picker_band_usa": "EE. UU.",
    "scanner.picker_band_uk": "REINO UNIDO",
    "scanner.picker_band_canada": "CANADÁ",
    "scanner.picker_band_japan": "JAPÓN",
    "scanner.picker_band_europe": "EUROPA",
    "scanner.picker_private_marker": "privado",
    "scanner.universe_refused": "{universe} aún no es público.",
    "scanner.not_available_for_market": "no disponible para este mercado",
    "scanner.na_reason_price_unit": "no se pudo confirmar la unidad del precio",
    "scanner.na_reason_generic": "no se pudo confirmar esta cifra",
    "scanner.sector_pill_financials": "Financieras",
    "scanner.sector_pill_materials_mining": "Materiales y Minería",
    "scanner.sector_pill_health_care": "Salud",
    "scanner.sector_pill_consumer": "Consumo",
    "scanner.sector_pill_industrials": "Industriales",
    "scanner.sector_pill_areits": "A-REITs",
    "scanner.sector_pill_all_technology": "Toda la Tecnología",
    "scanner.sector_pill_technology": "Tecnología",
    "scanner.sector_pill_healthcare": "Salud",
    "scanner.sector_pill_energy": "Energía",

    "scanner.sector_toggle_collapsed": "🏷 Filtrar por sector ▾",
    "scanner.sector_toggle_expanded": "🏷 Sectores ▴",

    "scanner.pulse_scanned_label": "Escaneado esta noche",
    "scanner.pulse_scanned_detail": "del {universe}",
    "scanner.pulse_undervalued_label": "Calificado INFRAVALORADO",
    "scanner.pulse_undervalued_detail": "{pct}% del universo",
    "scanner.pulse_mos_label": "Margen de seguridad mediano",
    "scanner.pulse_mos_detail": "precio vs. valor intrínseco",
    "scanner.pulse_quality_label": "Calidad ≥ 80 a precio bajo",
    "scanner.pulse_quality_detail": "alta calidad + MOS > 30%",

    "scanner.hist_heading": "Dónde cayeron los puntajes de valor de esta noche",
    "scanner.hist_caption": (
        "Cada barra es una banda de puntaje - la cola verde a la derecha "
        "es donde va la atención del escáner."
    ),
    "scanner.hist_desc": (
        "Gráfico de barras de los puntajes de valor de {n} acciones, "
        "agrupados en {buckets} bandas de puntaje - las barras más altas "
        "y verdes hacia la derecha son donde va la atención del escáner."
    ),
    "scanner.chart_no_data": "Aún no hay suficientes acciones con los datos necesarios para graficar.",

    "scanner.vmap_heading": "El Mapa de Valor - cada acción, un punto",
    "scanner.vmap_caption": (
        "Barateza a lo ancho, calidad hacia arriba. El rincón verde es "
        "donde lo barato se encuentra con la alta calidad - pasa el "
        "cursor sobre cualquier punto para ver su nombre, haz clic para "
        "abrir su página."
    ),
    "scanner.vmap_corner_label": "BARATA Y DE ALTA CALIDAD",
    "scanner.vmap_cap_note": "primeras {cap} de {total} mostradas - la lista completa está en la tabla de abajo",
    "scanner.vmap_clip_note": (
        "{n} acción(es) más allá del borde derecho del gráfico quedan "
        "fijadas ahí (un valor de MOS extremo aplastaría a todos los "
        "demás puntos)"
    ),
    "scanner.vmap_xaxis": "Margen de seguridad (barateza) →",
    "scanner.vmap_yaxis": "Calidad ↑",
    "scanner.vmap_hover_price": "Precio",
    "scanner.vmap_hover_mos": "MOS",
    "scanner.vmap_hover_quality": "Calidad",
    "scanner.vmap_hover_score": "Puntaje de Valor",
    "scanner.vmap_desc": (
        "Dispersión de {n} acciones, margen de seguridad a lo ancho y "
        "calidad hacia arriba - los principales destacados en el rincón "
        "barato y de alta calidad: {standouts}."
    ),

    "comparison.empty_message": "Busca dos o más tickers arriba para ejecutar una Comparación.",
    "comparison.add_company": "+ Añadir empresa",
    "comparison.compare_button": "Comparar",
    "comparison.need_two_warning": "Ingresa al menos dos tickers para comparar.",
    "comparison.max_tickers_warning": (
        "Puedes comparar hasta {cap} empresas a la vez - mostrando las "
        "primeras {cap} de las {entered} que ingresaste."
    ),
    "comparison.popular_pairs_label": "Comparaciones populares",
    "comparison.h2h_heading": "Cara a cara",
    "comparison.h2h_metric_col": "Métrica",
    "comparison.h2h_price_model": "Precio &rarr; Estimación del modelo",
    "comparison.h2h_quality_moat": "Calidad / Foso",
    "comparison.h2h_roic_wacc": "ROIC vs WACC",
    "comparison.h2h_caption": (
        "Una comparación descrita de cálculos declarados, no una "
        "recomendación - la cifra en verde en cada línea es simplemente "
        "el número más alto, nada más."
    ),
    "comparison.h2h_score_top200": "Puntuación de valor (Top 200)",
    "comparison.h2h_top200_caption": (
        "La misma puntuación con la que el Top 200 clasifica - excluye "
        "la atención/noticias en vivo de hoy."
    ),

    "comparison.save_button": "\U0001F4BE Guardar esta comparación",
    "comparison.save_signin_prompt": "Inicia sesión para guardar esta comparación.",
    "comparison.save_signin_cta": "Iniciar sesión",
    "comparison.save_caption": "Guarda estas {count} empresas como una lista con nombre.",
    "comparison.save_name_label": "Nombre de la lista",
    "comparison.save_name_placeholder": "p. ej. Mis favoritas de retail",
    "comparison.save_confirm": "Guardar",
    "comparison.save_success": "Se guardó “{name}”.",
    "comparison.error_name_required": "Ingresa un nombre para esta lista.",
    "comparison.error_name_too_long": "Usa un nombre más corto (60 caracteres o menos).",
    "comparison.error_no_tickers": "Aún no hay nada que guardar.",
    "comparison.error_not_signed_in": "Inicia sesión para guardar esta comparación.",
    "comparison.error_name_taken": "Ya tienes una lista con ese nombre.",
    "comparison.saved_lists_heading": "Mis listas guardadas",
    "comparison.no_saved_lists": "Aún no tienes listas guardadas.",
    "comparison.list_ticker_count": "{count} empresas",
    "comparison.load_button": "Cargar",
    "comparison.rename_button": "Renombrar",
    "comparison.delete_button": "Eliminar",
    "comparison.rename_name_label": "Nuevo nombre",
    "comparison.rename_confirm": "Guardar nombre",
    "comparison.rename_cancel": "Cancelar",
    "comparison.delete_confirm_question": "¿Eliminar “{name}”? Esto no se puede deshacer.",
    "comparison.delete_confirm_yes": "Sí, eliminar",
    "comparison.delete_confirm_cancel": "Cancelar",

    # TASK 55 (13 Nov 2026) - entrada compacta con chips, listas
    # guardadas editables, notas privadas (COMPARE_CHIP_ENTRY_LIVE).
    "comparison.chip_add_placeholder": "Agrega un ticker (ej. AAPL) - pega varios a la vez",
    "comparison.chip_add_button": "Agregar",
    "comparison.chip_remove_label": "{ticker} ✕",
    "comparison.saved_list_label": "Lista guardada",
    "comparison.no_list_selected": "+ Iniciar una lista nueva",
    "comparison.update_list_button": "Actualizar “{name}”",
    "comparison.more_actions_button": "Más",
    "comparison.save_as_new_button": "Guardar como lista nueva",
    "comparison.notes_column_header": "Mis notas",
    "comparison.notes_caption": "Notas privadas - solo visibles para ti. Haz clic en una celda para escribir; se guardan automáticamente.",
    "comparison.error_note_too_long": "Usa como máximo 280 caracteres en la nota.",

    # TASK 58 (14 Nov 2026) - multiselect de Empresas, "+ Iniciar una
    # lista nueva", Comparar/Guardar en una sola fila (sigue detrás de
    # COMPARE_CHIP_ENTRY_LIVE).
    "comparison.companies_label": "Empresas",
    "comparison.companies_placeholder": "Escribe un ticker o el nombre de la empresa",
    "comparison.companies_caption": "{count} empresas · escribe un ticker o el nombre de la empresa y presiona Enter",
    "comparison.clear_all_link": "Borrar todo",
    "comparison.save_new_list_button": "Guardar como lista nueva…",

    # Mega-batch Part 7: tablero semanal del Calendario de resultados.
    "calendar.subtitle": "Todos los informes de esta semana, de un vistazo.",
    "calendar.methodology": (
        "Fechas según el proveedor de datos; las fechas confirmadas se "
        "marcan con ✓, las estimadas con ~. Descripciones de cálculos, "
        "no recomendaciones."
    ),
    "calendar.filter_all": "Todos",
    "calendar.filter_my_tickers": "Mis tickers",
    "calendar.filter_universe": "Universo...",
    "calendar.filter_sign_in": "Inicia sesión (arriba a la izquierda) para filtrar por tus propios tickers.",
    "calendar.filter_empty_my_tickers": "Todavía no has guardado nada en tu watchlist, cartera o alertas.",
    "calendar.week_this": "Esta semana",
    "calendar.week_next": "Próxima semana",
    "calendar.today_badge": "Hoy",
    "calendar.status_reported": "✓ reportado",
    "calendar.status_expected": "~ previsto",
    "calendar.pending_reanalysis": "reanálisis pendiente",
    "calendar.pending_before_after": "antes/después próximamente",
    "calendar.later_heading": "Más adelante este mes",
    "calendar.empty_week": "Nada reportado ni previsto esta semana.",
    "calendar.empty_next_week": "Nada previsto para la próxima semana todavía.",
    "calendar.empty_later": "Nada más previsto este mes todavía.",
    "calendar.deep_dive_link": "Análisis a fondo →",
    "calendar.weekend_note": "También reportando este fin de semana:",

    "portfolio.title": "Mi cartera",
    "portfolio.signin_prompt": (
        "Inicia sesión (arriba a la izquierda) para seguir aquí tus "
        "posiciones de largo plazo. Esto es privado para tu cuenta - "
        "nadie más, incluidos otros visitantes conectados, puede verlo."
    ),
    "portfolio.scoring_spinner": "Puntuando tus posiciones...",

    "portfolio.pulse.scope_all": "Todas las carteras",
    "portfolio.pulse.holdings_count": "{n} posición(es)",
    "portfolio.pulse.tile_value": "Valor total",
    "portfolio.pulse.tile_today": "Hoy",
    "portfolio.pulse.tile_return": "Retorno total",
    "portfolio.pulse.tile_income": "Ingresos este año fiscal",
    "portfolio.pulse.tile_health": "Salud de la cartera",
    "portfolio.pulse.since_buy": "desde la compra",
    "portfolio.pulse.weighted_avg": "promedio ponderado · 0-100",
    "portfolio.pulse.div_franking": "dividendos recibidos + franking",
    "portfolio.pulse.footnote_price": "{n} posición(es) sin precio en vivo excluida(s).",
    "portfolio.pulse.footnote_buy": "{n} posición(es) sin precio de compra excluida(s).",
    "portfolio.pulse.caption": (
        "Cada cifra de arriba es un cálculo que esta página ya hace a partir de tus "
        "posiciones - cálculos descritos, no un consejo. Esta franja no consulta nada nuevo."
    ),
    "portfolio.holdings.stock_as_fund_notice": (
        "Guardada como acción; el proveedor de datos la reporta como fondo. Edita la "
        "posición para cambiar su tipo. ({tickers})"
    ),
    "portfolio.switcher.all": "\U0001F4E6 Todas las carteras",
    "portfolio.switcher.new_manage": "＋ Nueva / gestionar",
    "portfolio.switcher.count_only": "{n} posición(es)",
    "portfolio.switcher.value_and_count": "{value} · {n} posición(es)",
    "portfolio.firstvisit.headline": "Sigue lo que tienes de la misma forma en que este sitio puntúa todo lo demás",
    "portfolio.firstvisit.step1_h": "Añade tu primera posición",
    "portfolio.firstvisit.step1_p": (
        "Ticker, acciones, precio de compra - o importa el CSV de tu bróker con un clic."
    ),
    "portfolio.firstvisit.step2_h": "Obtén cada puntuación, en vivo",
    "portfolio.firstvisit.step2_p": (
        "Salud, ingresos con franking, progreso desde la compra - calculado cada "
        "noche para lo que realmente tienes."
    ),
    "portfolio.firstvisit.step3_h": "Ponla a prueba de estrés",
    "portfolio.firstvisit.step3_p": (
        "Réplicas de crisis, Monte Carlo, la caja de arena de rebalanceo y El Peaje "
        "- sobre tu cartera real, sin tocarla."
    ),
    "portfolio.firstvisit.cta_add": "＋ Añadir primera posición",
    "portfolio.firstvisit.cta_import": "Importar CSV del bróker",
    "portfolio.firstvisit.caption": (
        "Cálculos descritos a partir de lo que ingresas, calculados igual para "
        "todos - nunca un consejo sobre qué comprar o vender."
    ),

    "portfolio.tab_holdings": "\U0001F4BC Posiciones",
    "portfolio.tab_income": "\U0001F4B0 Ingresos",
    "portfolio.tab_tax": "\U0001F9FE Impuestos",
    "portfolio.tab_overview": "\U0001F4CA Resumen y P/L",
    "portfolio.tab_health": "\U0001FA7A Salud y noticias",
    "portfolio.tab_progress": "\U0001F4C8 Progreso",
    "portfolio.tab_etfs": "\U0001F9FA Mis ETFs",
    "portfolio.tab_stress": "\U0001F9EA Prueba de estrés",
    "portfolio.tab_ask": "\U0001F4AC Preguntar",
    "portfolio.tab_alerts": "\U0001F514 Mis alertas",

    "portfolio.tax.caption": (
        "Cifras de CGT (impuesto a las ganancias de capital) por posición, a partir de "
        "tus propios datos, con la tasa marginal que definas abajo. Cálculos descritos a "
        "partir de tus datos - no es asesoría fiscal; confírmalo con tu contador."
    ),
    "portfolio.tax.rate_label": "Tu tasa marginal de impuestos (%)",
    "portfolio.tax.rate_save": "Guardar",
    "portfolio.tax.rate_saved_toast": "Guardado.",
    "portfolio.tax.rate_combined_note": (
        "Esta vista combinada usa una tasa temporal solo para esta sesión - cambia a "
        "una sola cartera arriba para guardar tu tasa de impuestos."
    ),
    "portfolio.tax.no_rate": "Ingresa tu tasa marginal de impuestos arriba para ver las cifras estimadas.",
    "portfolio.tax.tile_realised": "Ganancias realizadas, este año fiscal",
    "portfolio.tax.tile_realised_empty": "No hay ventas registradas este año fiscal",
    "portfolio.tax.tile_unrealised": "Ganancias no realizadas (total)",
    "portfolio.tax.tile_est_cgt": "CGT estimado si vendieras todo hoy",
    "portfolio.tax.tile_est_cgt_sub": "a tu tasa marginal del {rate:.0f}%, pérdidas compensadas contra ganancias",
    "portfolio.tax.tile_est_cgt_no_rate": "define tu tasa arriba",
    "portfolio.tax.col_holding": "Posición",
    "portfolio.tax.col_held_since": "En cartera desde",
    "portfolio.tax.col_cost_base": "Base de costo",
    "portfolio.tax.col_value": "Valor",
    "portfolio.tax.col_gain": "Ganancia no realizada",
    "portfolio.tax.col_discount": "Estado del descuento",
    "portfolio.tax.col_est_tax": "Impuesto estimado si se vende",
    "portfolio.tax.status_loss": "— (actualmente en pérdida)",
    "portfolio.tax.status_au_eligible": "✓ elegible",
    "portfolio.tax.status_au_pending": "⏳ en {n} días ({date})",
    "portfolio.tax.status_us_eligible": "largo plazo",
    "portfolio.tax.status_us_pending": "largo plazo en {n} días",
    "portfolio.tax.est_tax_both": "{now} ahora → {later} si esperas",
    "portfolio.tax.est_tax_offset": "compensa {amount}",
    "portfolio.tax.csv_button": "⬇ Resumen de fin de año para tu contador (CSV)",
    "portfolio.tax.fy_rule": (
        "Las ganancias realizadas siguen la convención de cada posición: las "
        "posiciones AU (AUD) usan el año fiscal australiano (1 jul-30 jun); el "
        "resto usa el año calendario de EE.UU. (1 ene-31 dic)."
    ),
    "portfolio.tax.us_note": (
        "El descuento CGT del 50% modelado arriba es la regla australiana de 12 "
        "meses. Las posiciones de EE.UU. muestran un estado de largo/corto plazo "
        "solo como referencia, sin aplicar ningún descuento aquí - confirma con tu "
        "contador la tasa de ganancias de capital a largo plazo de EE.UU. que te "
        "corresponde."
    ),
    "portfolio.tax.empty": "Aún no hay posiciones con una base de costo.",

    "portfolio.income_fwd.heading": "Próximos 12 meses",
    "portfolio.income_fwd.empty": "Aún no hay suficiente historial de pagos para proyectar.",
    "portfolio.income_fwd.tile_expected": "Ingreso esperado",
    "portfolio.income_fwd.tile_expected_sub": "Con créditos de franking incluidos: {grossed}",
    "portfolio.income_fwd.tile_yield": "Rendimiento proyectado",
    "portfolio.income_fwd.tile_yield_sub": "Rendimiento proyectado con franking: {grossed}",
    "portfolio.income_fwd.tile_next": "Próximo pago",
    "portfolio.income_fwd.tile_next_sub": "{amount} esperado alrededor de {month}",
    "portfolio.income_fwd.chart_caption": (
        "Solo una estimación - asume que cada posición repite sus últimos 12 meses "
        "de pagos por el mismo monto y mes el próximo año. No es una promesa de "
        "ingresos futuros."
    ),
    "portfolio.income_fwd.goal_heading": "Meta de ingresos",
    "portfolio.income_fwd.goal_input": "Meta de ingresos anual (AUD)",
    "portfolio.income_fwd.goal_combined_note": (
        "Cambia a una sola cartera para definir y guardar una meta de ingresos - "
        "esta cifra no se guarda en la vista combinada."
    ),
    "portfolio.income_fwd.goal_progress": (
        "{pct:.0f}% de tu meta al rendimiento proyectado actual con franking "
        "({yield_pct:.1f}%). Invertir unos {gap} más a este rendimiento cerraría "
        "la brecha."
    ),
    "portfolio.income_fwd.goal_no_yield": (
        "Define una meta cuando esta cartera tenga un rendimiento proyectable "
        "para seguir tu progreso."
    ),

    "portfolio.etfs.empty": "No hay ETFs en esta cartera.",
    "portfolio.etfs.summary_title": "Resumen del bloque de ETFs",
    "portfolio.etfs.col_ticker": "Ticker",
    "portfolio.etfs.col_allocation": "Asignación",
    "portfolio.etfs.col_value": "Valor",
    "portfolio.etfs.col_mer": "Comisión (MER)",
    "portfolio.etfs.col_fee_cost": "Comisión anual (A$)",
    "portfolio.etfs.mer_na": "n/d",
    "portfolio.etfs.mer_na_tooltip": "comisión no disponible",
    "portfolio.etfs.mer_source_note": "fuente: {source}, al {date}",
    "portfolio.etfs.totals_fee_cost_label": "Comisión total",
    "portfolio.etfs.col_return": "Rentabilidad anual",
    "portfolio.etfs.col_yield": "Rendimiento (TTM)",
    "portfolio.etfs.col_corr_sp500": "Correl. vs S&P 500",
    "portfolio.etfs.col_corr_asx200": "Correl. vs ASX 200",
    "portfolio.etfs.col_top_exposure": "Mayor exposición",
    "portfolio.etfs.totals_label": "Total del bloque",
    "portfolio.etfs.blended_label": "Ponderado",
    "portfolio.etfs.caption_return": (
        "* Rentabilidad total histórica a partir del precio + "
        "distribuciones, neta de la comisión interna del fondo - un "
        "cálculo descrito a partir de datos pasados, no una proyección."
    ),
    "portfolio.etfs.cards_title": "Detalle de los fondos",
    "portfolio.etfs.sector_chart_title": "Ponderación por sector",
    "portfolio.etfs.top10_title": "Las 10 principales posiciones",
    "portfolio.etfs.full_list_link": "Lista completa en el emisor →",
    "portfolio.etfs.issuer_link_label": "Página del emisor ↗",
    "portfolio.etfs.deep_dive_label": "Deep Dive ↗",
    "portfolio.etfs.category_label": "Categoría",
    "portfolio.etfs.no_sector_data": "Ponderación por sector no disponible para este fondo.",
    "portfolio.etfs.no_top_holdings": "Principales posiciones no disponibles para este fondo.",
    "portfolio.etfs.overlap_title": "Solapamiento con tus posiciones directas",
    "portfolio.etfs.overlap_match": (
        # Same "\\$" escaping as the EN template - see its comment.
        "⚠ {underlying} - en posición directa (A\\${direct}) y a través de "
        "{etf} (ponderación {weight}%, ≈A\\${indirect}) - combinado ≈A\\${combined}"
    ),
    "portfolio.etfs.overlap_none": (
        "No se encontró solapamiento entre tus posiciones directas y las "
        "10 principales publicadas de tus ETFs."
    ),
    "portfolio.etfs.top5_title": "Las 5 mayores exposiciones combinadas",
    "portfolio.etfs.topn_title": "Las {n} mayores exposiciones combinadas",
    "portfolio.etfs.overlap_caption": (
        "Calculado a partir de las 10 principales posiciones publicadas "
        "de cada fondo - aproximado; un cálculo descrito, no una "
        "recomendación."
    ),
    "portfolio.etfs.whatif_title": "Proyector \"qué pasaría si\"",
    "portfolio.etfs.whatif_horizon_label": "Años",
    "portfolio.etfs.whatif_rate_label": "Rentabilidad anual asumida %",
    "portfolio.etfs.whatif_result": (
        # Same "\\$" escaping as the EN template - see its comment.
        "Al {rate}% anual durante {years} años, tu bloque de ETFs actual "
        "de A\\${value} pasaría a ser aproximadamente A\\${result}."
    ),
    "portfolio.etfs.whatif_no_rate": (
        "No hay suficientes datos históricos de rentabilidad para sugerir "
        "una tasa de partida - fija una tú mismo."
    ),
    "portfolio.etfs.whatif_caption": "Un cálculo \"qué pasaría si\" a la tasa que fijes - no es una previsión.",
    "portfolio.etfs.na": "—",

    "portfolio.stress.empty": "Añade una posición con precio en vivo para ejecutar una prueba de estrés.",
    "portfolio.stress.loading_spinner": "Reproduciendo tus posiciones sobre precios históricos...",
    "portfolio.stress.intro_caption": (
        "Tus posiciones y ponderaciones actuales aplicadas a precios + "
        "distribuciones históricas reales - hechos sobre el pasado, no "
        "predicciones sobre el futuro."
    ),
    "portfolio.stress.max_downside_title": "MÁXIMA CAÍDA",
    "portfolio.stress.max_upside_title": "MÁXIMA SUBIDA",
    "portfolio.stress.downside_line": (
        "{pct}% (A\\${value}) · {peak} a {trough} · {months} meses para recuperarse"
    ),
    "portfolio.stress.downside_line_no_recovery": (
        "{pct}% (A\\${value}) · {peak} a {trough} · aún sin recuperar"
    ),
    "portfolio.stress.upside_line": "{pct}% (A\\${value}) · {start} a {end}",
    "portfolio.stress.no_data": "No hay suficiente historial de precios compartido entre tus posiciones para reproducir esto todavía.",
    "portfolio.stress.drawdown_chart_title": "Historial de caídas",
    "portfolio.stress.drawdown_chart_caption": "Peor caída desde un máximo: {pct}%",
    "portfolio.stress.upside_chart_title": "Historial de subida",
    "portfolio.stress.upside_chart_caption": "Mejores 12 meses: +{pct}%",
    "portfolio.stress.runup_chart_title": "Recuperación desde el inicio",
    "portfolio.stress.runup_chart_caption": "Crecimiento desde el inicio: +{pct}%",
    "portfolio.stress.replayed_return_line": "Rentabilidad reproducida a {years} años: {pct}% anual",
    "portfolio.stress.crisis_table_title": "Repeticiones de crisis",
    "portfolio.stress.rally_table_title": "Repeticiones de repuntes",
    "portfolio.stress.col_window": "Periodo",
    "portfolio.stress.col_shock": "Choque",
    "portfolio.stress.col_move_pct": "Movimiento de la cartera",
    "portfolio.stress.col_move_value": "Movimiento de la cartera (AUD)",
    "portfolio.stress.col_best_defender": "Mejor defensa",
    "portfolio.stress.col_worst_hit": "Más golpeada",
    "portfolio.stress.col_biggest_engine": "Mayor motor",
    "portfolio.stress.col_drag": "Mayor lastre",
    "portfolio.stress.estimated_flag": "◆ estimado (aproximado vía sector/índice × beta)",
    "portfolio.stress.data_fault_note": (
        "⚠ {tickers}: se detectó un fallo de datos de ajuste por split en "
        "el historial de precios de este valor - se excluye de todos los "
        "números de esta pestaña para que no distorsione las cifras de la "
        "cartera."
    ),
    "portfolio.stress.data_fault_cell": "⚠ fallo de datos — excluido",
    "portfolio.stress.data_fault_headline_suppressed": (
        "⚠ Cifras de la cartera ocultas: {tickers} tienen un fallo de "
        "datos y juntos representan el {pct}% del valor de esta cartera - "
        "demasiado para excluir y aun así mostrar una cifra fiable de "
        "caída, mejores 12 meses o rentabilidad reproducida a nivel de "
        "cartera. Las filas por posición debajo siguen mostrando lo que "
        "hay disponible."
    ),
    "portfolio.stress.data_fault_admin_diagnostics_title": "Admin: qué activó el aviso",
    "portfolio.stress.data_fault_admin_diagnostic_row": (
        "{ticker}: {move_pct}% el {date} (umbral ±{threshold_pct}%)"
    ),
    "portfolio.stress.shock_grid_title": "Cuadrícula de choques",
    "portfolio.stress.shock_grid_beta_line": "Beta de la cartera (vs. un índice combinado S&P 500 / ASX 200): {beta}",
    "portfolio.stress.shock_grid_caption": (
        "Un modelo simple ponderado por beta, no una repetición histórica - "
        "una cartera de beta baja amortigua las caídas y también atenúa las "
        "subidas por el mismo mecanismo."
    ),
    "portfolio.stress.rebalance_title": "⚖️ Simulador de reponderación",
    "portfolio.stress.rebalance_never_suggests": (
        "Este sitio nunca sugiere ponderaciones - las cifras de abajo son "
        "pruebas retrospectivas sobre los precios pasados reales de esta "
        "combinación, no un consejo de inversión. Puedes fijar tú mismo las "
        "ponderaciones \"qué pasaría si\" cuando quieras."
    ),
    "portfolio.stress.rebalance_never_modifies": (
        "Nada aquí cambia tu cartera real - esto es solo un cálculo \"qué "
        "pasaría si\"."
    ),
    "portfolio.stress.rebalance_optimizer_caption": (
        "Lo que esta combinación ha sido capaz de lograr, históricamente:"
    ),
    "portfolio.stress.bounds_up_label": "Mejor rentabilidad reproducida (periodo completo, anual)",
    "portfolio.stress.bounds_up_note": (
        "la combinación con la mejor rentabilidad anualizada durante "
        "toda la reproducción de 15 años - ya no los 12 meses más "
        "afortunados"
    ),
    "portfolio.stress.bounds_dd_label": (
        "Caída menos profunda, con cualquier combinación de estos tickers"
    ),
    "portfolio.stress.bounds_dd_note": "hallada en ese mismo conjunto de combinaciones",
    "portfolio.stress.bounds_bal_label": "Mejor equilibrio (rentabilidad por unidad de caída)",
    "portfolio.stress.bounds_bal_note": (
        "la combinación con la mejor relación entre rentabilidad "
        "reproducida y caída máxima - normalmente la referencia más "
        "informativa de las tres"
    ),
    "portfolio.stress.bounds_mix_toggle": "Mostrar la combinación que logró esto",
    "portfolio.stress.bounds_footnote": (
        "Ninguna combinación se rellena automáticamente por ti - fija tus "
        "propias ponderaciones abajo y observa cómo se actualiza la tabla. "
        "*La mejor combinación de los últimos 15 años no es necesariamente "
        "la mejor para los próximos 15.*"
    ),
    # Part 50 (50.2, ES drafts - not reviewed by a native speaker)
    "portfolio.stress.bounds_span_note": "sobre todo el repaso de ~{years} años",
    "portfolio.stress.bounds_vs_table_window_caption": (
        "Los recuadros de arriba repasan todo el historial compartido; la "
        "fila de repaso de esta tabla usa 10 años — ventanas distintas dan "
        "números distintos."
    ),
    "portfolio.stress.optimizer_computing": (
        "Buscando las mejores y peores combinaciones para estos tickers…"
    ),
    "portfolio.stress.rebalance_scale_button": "Ajustar mis cifras al 100% ↺",
    "portfolio.stress.rebalance_scale_caption": (
        "Ajustar conserva tus propias proporciones y solo corrige la "
        "aritmética - p. ej. 40 / 30 / 27,5 (total 97,5%) pasa a ser "
        "41,0 / 30,8 / 28,2."
    ),
    "portfolio.stress.rebalance_dollar_chips_caption": (
        "Lo que este cambio significa en dólares (diferencia con tus posiciones actuales):"
    ),
    "portfolio.stress.rebalance_chip_buy": "comprar",
    "portfolio.stress.rebalance_chip_sell": "vender",
    "portfolio.stress.rebalance_toll_caption": (
        "Llevar a cabo este cambio implicaría vender {total} de "
        "posiciones - vender tiene un costo real (CGT + corretaje). "
        "Calcula el costo en {toll_tab}."
    ),
    "portfolio.stress.rebalance_weight_total": "Total: {total}% (debe ser 100% para comparar)",
    "portfolio.stress.rebalance_weight_over_banner": (
        "El total es {total}% - son {diff} puntos porcentuales por encima del "
        "100%. Reduce una o más ponderaciones de abajo en un total de {diff} "
        "para ver la comparación."
    ),
    "portfolio.stress.rebalance_weight_under_banner": (
        "El total es {total}% - son {diff} puntos porcentuales por debajo del "
        "100%. Añade {diff} más entre las ponderaciones de abajo para ver la "
        "comparación."
    ),
    "portfolio.stress.rebalance_reset": "Restablecer a las ponderaciones actuales",
    # Part 49 (ES drafts - not reviewed by a native speaker, flagged in the
    # Part report per the instruction's own "ES drafts flagged" request).
    "portfolio.stress.rebalance_mixes_caption": "Combinaciones guardadas · {scope}",
    "portfolio.stress.rebalance_mixes_scope_named": "esta cartera ({name})",
    "portfolio.stress.rebalance_mixes_scope_all": "todas las carteras (combinadas)",
    "portfolio.stress.rebalance_mixes_save_chip": "\U0001F4BE Guardar los valores actuales como…",
    "portfolio.stress.rebalance_mixes_chip_label": "{name} · guardada el {date}",
    "portfolio.stress.rebalance_mixes_save_name_placeholder": "p. ej. Escenario de baja de tasas",
    "portfolio.stress.rebalance_mixes_save_button": "Guardar",
    "portfolio.stress.rebalance_mixes_cancel_button": "Cancelar",
    "portfolio.stress.rebalance_mixes_name_empty_error": "Ingresa un nombre.",
    "portfolio.stress.rebalance_mixes_duplicate_error": 'Ya tienes una combinación llamada "{name}".',
    "portfolio.stress.rebalance_mixes_cap_reached": (
        "Alcanzaste el límite de 10 combinaciones para esta cartera — elimina una "
        "en Administrar antes de guardar una nueva."
    ),
    "portfolio.stress.rebalance_mixes_save_success": 'Se guardó "{name}".',
    "portfolio.stress.rebalance_mixes_manage_toggle": "✏ Administrar",
    "portfolio.stress.rebalance_mixes_manage_none_loaded": "Carga una combinación arriba para renombrarla o eliminarla.",
    "portfolio.stress.rebalance_mixes_rename_label": "Renombrar a",
    "portfolio.stress.rebalance_mixes_rename_button": "Renombrar",
    "portfolio.stress.rebalance_mixes_rename_success": 'Se renombró a "{name}".',
    "portfolio.stress.rebalance_mixes_delete_button": 'Eliminar "{name}"…',
    "portfolio.stress.rebalance_mixes_delete_confirm_warning": '¿Eliminar "{name}"? Esto no se puede deshacer.',
    "portfolio.stress.rebalance_mixes_delete_confirm_yes": "Sí, eliminar",
    "portfolio.stress.rebalance_mixes_delete_cancel": "Cancelar",
    "portfolio.stress.rebalance_mixes_delete_success": 'Se eliminó "{name}".',
    "portfolio.stress.rebalance_mixes_ignored_caption": "Ya no está en cartera, ignorado: {tickers}",
    "portfolio.stress.rebalance_mixes_save_changes_button": '\U0001F4BE Guardar cambios en "{name}"',
    "portfolio.stress.whatif_table_title": "Actual vs. qué pasaría si",
    "portfolio.stress.col_metric": "Métrica",
    "portfolio.stress.col_current": "Actual",
    "portfolio.stress.col_whatif": "Qué pasaría si",
    "portfolio.stress.col_delta": "Δ",
    "portfolio.stress.metric_max_downside": "Máxima caída",
    "portfolio.stress.metric_max_upside": "Máxima subida",
    "portfolio.stress.metric_covid_replay": "Repetición COVID",
    "portfolio.stress.metric_covid_recovery": "Recuperación COVID",
    "portfolio.stress.metric_beta": "Beta",
    "portfolio.stress.metric_replayed_10y": "Rentabilidad reproducida a 10 años anual",
    # Part 50 (50.3b): etiqueta actualizada, deja de tener estilo cursiva/
    # atenuado (ver app.py) - misma cifra, mismo cálculo.
    "portfolio.stress.metric_mc_range": "Rango de Monte Carlo (1 año, percentil 5–95)",
    "portfolio.stress.per_holding_table_title": "Detalle por posición",
    "portfolio.stress.col_ticker": "Ticker",
    "portfolio.stress.col_weight": "Ponderación",
    "portfolio.stress.col_beta": "Beta",
    "portfolio.stress.col_worst_drawdown": "Peor caída (15 años)",
    "portfolio.stress.col_best_12m": "Mejores 12 meses",
    "portfolio.stress.monte_carlo_title": "Monte Carlo (banda a 1 año)",
    # Part 50 (50.3a, ES draft)
    "portfolio.stress.monte_carlo_current_only_caption": (
        "Simula tu cartera ACTUAL — la combinación hipotética del "
        "simulador tiene su propia fila de Monte Carlo en la comparación "
        "de arriba."
    ),
    "portfolio.stress.monte_carlo_band_line": (
        "Percentil 5-95: {p5}% a {p95}% (A\\${p5_value} a A\\${p95_value})"
    ),
    "portfolio.stress.monte_carlo_p5_sublabel": "percentil 5 - 1 año de cada 20, peor",
    "portfolio.stress.monte_carlo_p95_sublabel": "percentil 95 - 1 año de cada 20, mejor",
    "portfolio.stress.monte_carlo_median_label": "mediana {pct}%",
    "portfolio.stress.monte_carlo_hist_caption": (
        "Dónde cayeron los 5.000 años simulados - la mayoría se agrupa cerca del centro, "
        "los bordes marcados recortan el 5% extremo de cada lado."
    ),
    "portfolio.stress.monte_carlo_built_from_partial": (
        "Simulado a partir de {n} de tus {m} posiciones (el resto no tiene "
        "12 meses de historial), sobre {k} meses de historial mensual "
        "compartido."
    ),
    "portfolio.stress.monte_carlo_built_from_all": (
        "Simulado a partir de las {n} posiciones, sobre {k} meses de "
        "historial mensual compartido."
    ),
    "portfolio.stress.monte_carlo_suppressed": (
        "Simulación suprimida: el {pct}% del valor de la cartera "
        "({tickers}) está actualmente excluido por un fallo de datos, así "
        "que una simulación del resto no representaría a la cartera "
        "completa."
    ),
    "portfolio.stress.monte_carlo_caption": (
        "5.000 años simulados remuestreados a partir de los meses "
        "históricos reales de tus posiciones. Basado en que el pasado se "
        "comporte como el futuro - lo cual puede no ocurrir. No es una "
        "predicción."
    ),
    # Part 50 (50.1, ES drafts - not reviewed by a native speaker)
    "portfolio.stress.newmoney_expander_title": "\U0001F4B5 Invertir dinero nuevo con esta combinación",
    "portfolio.stress.newmoney_deposit_label": "Dinero nuevo a invertir (AUD)",
    "portfolio.stress.newmoney_mode_label": "Modo de asignación",
    "portfolio.stress.newmoney_mode_a": "Dividir por % de la combinación",
    "portfolio.stress.newmoney_mode_b": "Completar hacia la combinación",
    "portfolio.stress.newmoney_mode_c": "Apuntar a la asignación original",
    # TASK 73 (22 Nov 2026) - ES equivalents of the EN block above (same
    # key names, same fragment-joining logic in app.py).
    "portfolio.stress.newmoney_explain_a_how": (
        "Cómo funciona: El dinero nuevo se divide exactamente según tus "
        "porcentajes de combinación. Lo que ya tienes se ignora."
    ),
    "portfolio.stress.newmoney_explain_a_example": (
        "Ejemplo: {h1} es el {mix1}% de la combinación, así que recibe "
        "{mix1}% × {deposit} = {buy1}."
    ),
    "portfolio.stress.newmoney_explain_a_example_over": (
        " {h2} recibe {mix2}% = {buy2}, aunque ya está por encima de su "
        "ponderación objetivo."
    ),
    "portfolio.stress.newmoney_explain_a_use": (
        "Úsalo cuando: quieras seguir comprando en las mismas "
        "proporciones cada vez. No corrige posiciones que se hayan "
        "desviado de la combinación."
    ),
    "portfolio.stress.newmoney_explain_b_how": (
        "Cómo funciona: 1) El valor de tu cartera hoy más el dinero "
        "nuevo es el nuevo total: {hold_now_total} + {deposit} = "
        "{new_total}. 2) El objetivo de cada posición = su % de "
        "combinación × ese total. 3) El dinero va solo a las posiciones "
        "que hoy valen menos que su objetivo, en proporción a cuánto les "
        "falta. Las posiciones que ya están en su objetivo o por encima "
        "no reciben nada. No se vende nada."
    ),
    "portfolio.stress.newmoney_explain_b_example": (
        "Ejemplo: el objetivo de {h1} es {mix1}% × {new_total} = "
        "{target1}. Tienes {hold1}, así que le faltan {gap1}."
    ),
    "portfolio.stress.newmoney_explain_b_example_over": (
        " El objetivo de {h2} es {target2}, pero tienes {hold2}, así "
        "que ya está por encima y recibe {zero}."
    ),
    "portfolio.stress.newmoney_explain_b_example_capped": (
        " Las brechas suman {gaps_total}, más que los {deposit} "
        "disponibles, así que cada una recibe la misma proporción de su "
        "brecha (alrededor del {pct}%)."
    ),
    "portfolio.stress.newmoney_explain_b_example_tail": " {h1} recibe {buy1}.",
    "portfolio.stress.newmoney_explain_b_use": (
        "Úsalo cuando: quieras que el valor actual de la cartera "
        "termine lo más cerca posible de la combinación."
    ),
    "portfolio.stress.newmoney_explain_c_how": (
        "Cómo funciona: 1) Lo que has invertido hasta ahora más el "
        "dinero nuevo es el nuevo total: {invested_total} + {deposit} = "
        "{new_total}. 2) El objetivo de cada posición = su % de "
        "combinación × ese total. 3) El dinero va solo a las posiciones "
        "donde has invertido menos que su objetivo, en proporción a "
        "cuánto les falta. Los movimientos de precio se ignoran: una "
        "posición que cayó no recibe más solo porque cayó."
    ),
    "portfolio.stress.newmoney_explain_c_example": (
        "Ejemplo: el objetivo de {h1} es {mix1}% × {new_total} = "
        "{target1}. Has invertido {inv1}, así que le faltan {gap1}."
    ),
    "portfolio.stress.newmoney_explain_c_example_over": (
        " {h2} está {pl2}, pero ya has invertido {inv2}, más que su "
        "objetivo de {target2}, así que recibe {zero}."
    ),
    "portfolio.stress.newmoney_explain_c_example_capped": (
        " Las brechas suman {gaps_total}, más que los {deposit} "
        "disponibles, así que cada una recibe alrededor del {pct}% de "
        "su brecha."
    ),
    "portfolio.stress.newmoney_explain_c_example_tail": " {h1} recibe {buy1}.",
    "portfolio.stress.newmoney_explain_c_use": (
        "Úsalo cuando: quieras que tu dinero invertido coincida con la "
        "combinación, sin importar cómo le haya ido a cada posición "
        "desde entonces. Su columna \"Ponderación de mercado después\" "
        "será distinta de la combinación, porque los precios se han "
        "movido."
    ),
    "portfolio.stress.newmoney_pl_up": "subió un {pct}%",
    "portfolio.stress.newmoney_pl_down": "bajó un {pct}%",
    "portfolio.stress.newmoney_col_holding": "Posición",
    "portfolio.stress.newmoney_col_mix_pct": "% combinación",
    "portfolio.stress.newmoney_col_invested": "Invertiste",
    "portfolio.stress.newmoney_col_hold_now": "Tienes ahora",
    "portfolio.stress.newmoney_col_target": "Objetivo tras el depósito",
    "portfolio.stress.newmoney_col_gap": "Brecha",
    "portfolio.stress.newmoney_col_target_invested": "Objetivo invertido",
    "portfolio.stress.newmoney_col_gap_to_target": "Brecha al objetivo",
    "portfolio.stress.newmoney_col_buys": "Este depósito compra",
    "portfolio.stress.newmoney_col_units": "≈ Unidades @ último cierre",
    "portfolio.stress.newmoney_col_weight_after": "Ponderación después",
    "portfolio.stress.newmoney_col_invested_weight_after": "Ponderación invertida después",
    "portfolio.stress.newmoney_col_market_weight_after": "Ponderación de mercado después",
    "portfolio.stress.newmoney_col_total": "Total",
    "portfolio.stress.newmoney_gap_over": "por encima",
    "portfolio.stress.newmoney_unallocated_caption": "Efectivo sin asignar: {amount}",
    "portfolio.stress.newmoney_missing_cost_basis_warning": (
        "Sin costo base registrado para: {tickers}. Apuntar a la "
        "asignación original necesita una cifra real de \"Invertiste\" "
        "para cada posición - un costo base de $0 haría que todo el "
        "depósito pareciera brecha pura y asignaría demasiado a esa "
        "posición. Este modo está desactivado hasta que se guarde un "
        "precio de compra/acciones para {tickers} en la pestaña "
        "Posiciones; mientras tanto usa Dividir por % de la combinación o "
        "Completar hacia la combinación."
    ),
    "portfolio.stress.newmoney_disclosure_caption": (
        "unidades redondeadas hacia abajo · el corretaje no está modelado "
        "(ver {toll_tab} para el costo real de las operaciones) · un "
        "cálculo descrito a partir de tus datos, no una recomendación de "
        "comprar nada."
    ),
    "portfolio.stress.newmoney_zero_caption": "Ingresa un monto arriba para ver qué compraría.",
    "portfolio.stress.newmoney_invested_caption": (
        "\"Invertiste\" es tu costo base registrado (acciones × precio de "
        "compra) para cada posición, y el % debajo es su ganancia/pérdida "
        "desde entonces. Si compraste una posición más de una vez, esto "
        "refleja solo las acciones/precio de compra guardados actualmente "
        "para ella, no un promedio de todas las compras."
    ),
    "portfolio.stress.footer_caption": (
        "Las correlaciones aumentan en pánicos severos; las repeticiones "
        "históricas lo capturan (ocurrió en los datos), la cuadrícula y la "
        "simulación lo subestiman en parte."
    ),
    "portfolio.stress.window.gfc": "Crisis financiera de 2008",
    "portfolio.stress.window.q4_2018": "4.º trimestre de 2018",
    "portfolio.stress.window.covid": "Desplome por COVID",
    "portfolio.stress.window.rate_shock_2022": "Shock de tipos de 2022",
    "portfolio.stress.window.post_gfc": "Repunte post-crisis de 2009",
    "portfolio.stress.window.melt_up_2016_17": "Subida de 2016-17",
    "portfolio.stress.window.covid_recovery": "Recuperación post-COVID",
    "portfolio.stress.window.ai_rally_2023_24": "Repunte de la IA 2023-24",
    "portfolio.stress.na": "—",

    # SECTION B, COMMIT B4 of instruction_top200_amendments_and_
    # currency_view.md (5 Oct 2026): la tabla de exposición cambiaria
    # junto a la prueba de estrés.
    "portfolio.currency_exposure.heading": "Exposición cambiaria",
    "portfolio.currency_exposure.col_currency": "Moneda",
    "portfolio.currency_exposure.col_value": "Valor",
    "portfolio.currency_exposure.col_share": "Parte de la cartera",
    "portfolio.currency_exposure.col_rate_vs_average": "Tipo vs. promedio de 10 años",
    "portfolio.currency_exposure.col_scenario_average": "Si el tipo vuelve al promedio",
    "portfolio.currency_exposure.col_scenario_plus": "Si el tipo alcanza +1σ",
    "portfolio.currency_exposure.col_scenario_minus": "Si el tipo cae a -1σ",
    "portfolio.currency_exposure.not_available": "no disponible",
    "portfolio.currency_exposure.total_foreign_label": "Total en monedas extranjeras",
    "portfolio.currency_exposure.caption": (
        "Se cuenta según la moneda en que cotiza cada posición. Los fondos listados "
        "en un país que mantienen activos en otro (por ejemplo, un fondo listado en "
        "Australia que posee acciones de EE. UU.) se cuentan aquí según su moneda de "
        "cotización, aunque su valor también se mueve con el tipo de cambio."
    ),

    # Owner's picks (7 Sep): "El Peaje" is the OWNER'S OWN suggested ES
    # rename for "The Toll" - applied here per the instruction, but
    # explicitly flagged as owner-reviewable (not a translation choice
    # made unilaterally) in this fix's own report.
    "portfolio.tab_switch": "\U0001FA99 El Peaje",
    "portfolio.switch.combined_view_note": (
        "Elige una cartera arriba (no \"Todas las carteras\") para usar El Peaje - "
        "necesita la tasa de impuesto/comisión de una sola cartera y sus bases de coste."
    ),
    "portfolio.switch.empty": "Añade una posición con precio en vivo para usar El Peaje.",
    "portfolio.switch.intro_caption": (
        "Una calculadora factual de coste de oportunidad, nunca una recomendación: vender una "
        "posición para comprar otra cuesta dinero real primero (impuesto sobre ganancias de "
        "capital + comisión en ambas operaciones) - esto muestra cuánto tendría que rendir de "
        "más la nueva posición cada año solo para compensar ese coste, según las propias "
        "estimaciones de valor razonable de este sitio."
    ),
    "portfolio.switch.settings_title": "Ajustes de El Peaje",
    "portfolio.switch.settings_caption": (
        "Tu tasa de impuesto marginal y comisión fija por operación, solo para esta cartera. "
        "Se usan únicamente en los cálculos de esta pestaña - nunca se comparten ni se envían a la API/MCP."
    ),
    "portfolio.switch.settings_tax_rate": "Tasa de impuesto marginal (%)",
    "portfolio.switch.settings_brokerage": "Comisión por operación (A$)",
    "portfolio.switch.settings_save": "Guardar ajustes",
    "portfolio.switch.settings_saved": "Ajustes guardados.",
    "portfolio.switch.settings_summary": "{tax}% impuesto &middot; A\\${brokerage}/operación",
    "portfolio.switch.settings_missing": (
        "Introduce y guarda tu tasa de impuesto y comisión arriba antes de ejecutar un análisis "
        "- esta herramienta nunca los adivina."
    ),
    "portfolio.switch.pair_title": "Elige un par",
    "portfolio.switch.from_label": "Vender (una posición que estás considerando vender)",
    "portfolio.switch.to_label": "Nueva oportunidad",
    "portfolio.switch.to_placeholder": "Busca por ticker o nombre de la empresa…",
    "portfolio.switch.lookup_btn": "Buscar",
    "portfolio.switch.lookup_not_found": (
        "No se encontraron datos de precio para {ticker} - revisa el ticker (formato Yahoo, "
        "p. ej. CSL.AX para ASX, AAPL para Nasdaq)."
    ),
    "portfolio.switch.years_label": "Periodo a analizar (años)",
    "portfolio.switch.iv_unavailable": (
        "Aún no hay una estimación de valor razonable para {ticker}, así que la parte de "
        "rendimiento esperado de este análisis no se puede calcular - las cifras del peaje "
        "(abajo) siguen siendo válidas por sí solas."
    ),
    "portfolio.switch.source_hand_built": "\U0001F4DA investigación hecha a mano",
    "portfolio.switch.source_auto": "\U0001F916 estimación del modelo nocturno",
    "portfolio.switch.side_by_side_title": "Comparación",
    "portfolio.switch.col_position": "Posición",
    "portfolio.switch.col_price": "Precio",
    "portfolio.switch.col_fair_value": "Valor razonable",
    "portfolio.switch.col_source": "Fuente",
    "portfolio.switch.col_upside": "Potencial hasta el valor razonable",
    "portfolio.switch.col_expected_return": "Rendimiento implícito en {years} años",
    "portfolio.switch.col_quality": "Calidad",
    "portfolio.switch.col_correlation": "Correlación con el resto de la cartera",
    "portfolio.switch.side_by_side_caption": (
        "El verde marca la lectura más fuerte del par en cada fila (para la correlación, más "
        "bajo es más fuerte - significa menos solapamiento con el resto de la cartera). Esto "
        "funciona en ambos sentidos - es igual de útil para mostrar que un cambio es mala idea "
        "que buena."
    ),
    "portfolio.switch.bridge_title": "El peaje del cambio",
    "portfolio.switch.bridge_caption": (
        "Vender {ticker} genera esto antes de que un solo dólar pueda reinvertirse en la nueva posición."
    ),
    "portfolio.switch.bridge_value": "Valor de venta (V)",
    "portfolio.switch.bridge_cost_base": "Base de coste (C)",
    "portfolio.switch.bridge_gain": "Ganancia de capital",
    "portfolio.switch.bridge_discount_applied": "Se aplica el descuento de 12 meses (50% de la ganancia es imponible)",
    "portfolio.switch.bridge_discount_not_applied": "Sin descuento de 12 meses (mantenida menos de 12 meses, ganancia imponible completa)",
    "portfolio.switch.bridge_taxable_gain": "Ganancia imponible",
    "portfolio.switch.bridge_tax": "Impuesto ({rate}%)",
    "portfolio.switch.bridge_brokerage": "Comisión (venta + compra, {each} cada una)",
    "portfolio.switch.bridge_proceeds": "Producto neto tras el peaje (P)",
    "portfolio.switch.bridge_toll_pct": "El peaje es el {pct}% del valor de la posición",
    "portfolio.switch.bridge_formula_title": "Cómo se calcula el peaje anualizado (Z)",
    "portfolio.switch.bridge_formula": (
        "Z = (V ÷ P) ^ (1/N) − 1, donde N es el periodo de {years} años de arriba. "
        "Es el rendimiento anual constante que la nueva posición debe superar a la anterior, "
        "durante N años, solo para cerrar la brecha que abrió el peaje."
    ),
    "portfolio.switch.bridge_z_line": "Peaje anualizado (Z): {pct}%/año durante {years} años",
    "portfolio.switch.bridge_tile_caption": "{ticker} - si el precio alcanza su valor razonable de {iv} en {years} años",
    "portfolio.switch.bridge_tile_toll_caption": "El peaje (impuesto + comisión, {years} años)",
    "portfolio.switch.bridge_tile_net_label": "NETO, según los números del modelo",
    "portfolio.switch.bridge_tile_net_hurdle_passes": "el cambio supera su propio umbral",
    "portfolio.switch.bridge_tile_net_hurdle_fails": "el cambio no alcanza su propio umbral",
    "portfolio.switch.bridge_tile_no_iv_note": (
        "{ticker} todavía no tiene una estimación de valor razonable, ni siquiera del modelo "
        "nocturno - se muestra solo el peaje del cambio."
    ),
    "portfolio.switch.bridge_returns_source_title": "De dónde salen los dos rendimientos implícitos:",
    "portfolio.switch.bridge_returns_source_line": (
        "{ticker}: precio {price} → valor razonable {iv} = {multiple}× en {years} años → {pct}%/año"
    ),
    "portfolio.switch.runway_edge_label": "El margen",
    "portfolio.switch.runway_gap_text": "{pct}%/año de brecha de rendimiento",
    "portfolio.switch.runway_net_text": "= {pct}%/año neto, tras el peaje",
    "portfolio.switch.runway_key_caption": (
        "recorrido = precio de hoy → tu valor razonable, comprimido en el periodo de tenencia "
        "· amarillo = el peaje, anualizado"
    ),
    "portfolio.switch.runway_caption": (
        "La barra rellena es el precio de hoy; la longitud completa de la pista es tu valor "
        "razonable. La fila inferior es el veredicto completo en una línea: brecha de "
        "rendimiento − peaje = margen neto. Los valores se recalculan a partir de los mismos "
        "resultados del motor que ya aparecen en la página."
    ),
    "portfolio.switch.twelve_month_chip": (
        "Vender ahora renuncia al descuento de 12 meses: el impuesto sería A\\${tax_now} ahora "
        "frente a A\\${tax_later} dentro de {days} día(s) más (suponiendo el mismo valor de venta) "
        "- una diferencia de A\\${extra}."
    ),
    "portfolio.switch.flag_twelve_month_confirmed": (
        "Mantenida más de 12 meses - el descuento de CGT ya aplica. Vender antes del {date} "
        "habría significado A\\${tax_without} de impuesto en vez de A\\${tax_with} - un costo de "
        "≈{pct}%/año en vez del {pct_actual}%/año actual."
    ),
    "portfolio.switch.verdict_title": "Veredicto",
    "portfolio.switch.verdict_passes": (
        "Según las propias estimaciones de valor razonable de este modelo, se estima que "
        "{to_ticker} supera a {from_ticker} en ≈{spread}%/año durante {years} años - superando "
        "el peaje de {toll}%/año por ≈{margin}%/año."
    ),
    "portfolio.switch.verdict_fails": (
        "Según las propias estimaciones de valor razonable de este modelo, se estima que "
        "{to_ticker} supera a {from_ticker} en ≈{spread}%/año durante {years} años - por debajo "
        "del peaje de {toll}%/año por ≈{margin}%/año."
    ),
    "portfolio.switch.verdict_no_iv": (
        "No hay suficientes datos de valor razonable en uno de los dos tickers (o en ambos) "
        "para comparar rendimientos esperados - solo se puede mostrar el peaje (arriba) para este par."
    ),
    "portfolio.switch.verdict_lead_passes": "Este cambio supera su propio umbral por ≈{margin}%/año.",
    "portfolio.switch.verdict_lead_fails": "Este cambio no alcanza su propio umbral por ≈{margin}%/año.",
    "portfolio.switch.verdict_disclaimer": (
        "Una descripción de la comparación de arriba - no es una recomendación de comprar, "
        "vender o mantener. Cambia los datos y esto se recalcula. \U0001F4DA = valor razonable "
        "de investigación hecha a mano · \U0001F916 = estimación del modelo nocturno (respaldo)."
    ),
    "portfolio.switch.flip_title": "¿Cuándo cambiaría esto?",
    "portfolio.switch.flip_body": (
        "Manteniendo constante la ventaja de rendimiento estimada de hoy de ≈{spread}%/año, "
        "el cambio recupera su peaje en unos {n} años — vender antes y gana el peaje; "
        "mantener más tiempo y vas por delante."
    ),
    "portfolio.switch.flip_never": (
        "Con la ventaja de rendimiento estimada de hoy en cero o por debajo, un periodo de "
        "tenencia más largo por sí solo nunca hace que este cambio alcance el punto de "
        "equilibrio - la ventaja misma tendría que volverse positiva primero."
    ),
    "portfolio.switch.flip_formula": (
        "N* = ln(V ÷ P) ÷ ln(1 + ventaja). V es el valor de venta antes de impuestos/corretaje, "
        "P es lo que queda tras el peaje, y la ventaja es el margen de rendimiento anual "
        "estimado de hoy (el rendimiento implícito del candidato menos el del ticker que "
        "mantienes). Al resolver N* se obtiene el número de años en el que el peaje anualizado "
        "igualaría exactamente esa ventaja."
    ),
    "portfolio.switch.race_label": "La carrera",
    "portfolio.switch.race_subtitle": "\\$10.000 mantenidos vs \\$10.000 cambiados:",
    "portfolio.switch.race_kept_label": "mantenido en {ticker}",
    "portfolio.switch.race_switched_label": "cambiado → {ticker}",
    "portfolio.switch.race_starts_lower_note": "empieza más abajo — el peaje se paga por adelantado",
    "portfolio.switch.race_breakeven_label": "punto de equilibrio ≈ {n}y",
    "portfolio.switch.race_xaxis_label": "años después del cambio",
    "portfolio.switch.race_yaxis_label": "valor",
    "portfolio.switch.race_caption": (
        "Ambas líneas componen los mismos dos rendimientos implícitos ya mostrados arriba; la "
        "línea del cambio empieza un peaje más abajo. El cruce es el punto de equilibrio que "
        "nombra el recuadro del reloj de arena. No es una predicción — es una proyección de tus "
        "propios datos de valor razonable."
    ),
    "portfolio.switch.race_caption_never": (
        "Ambas líneas componen los mismos dos rendimientos implícitos ya mostrados arriba; la "
        "línea del cambio empieza un peaje más abajo. Dentro de esta ventana de {years} años "
        "las dos líneas no se cruzan - el cambio todavía no ha recuperado su peaje. No es una "
        "predicción — es una proyección de tus propios datos de valor razonable."
    ),
    "portfolio.switch.race_desc_kept": "Mantenido en {ticker}: empieza en \\$10.000,00, termina en \\${end}.",
    "portfolio.switch.race_desc_switched": "Cambiado a {ticker}: empieza en \\${start}, termina en \\${end}.",
    "portfolio.switch.race_desc_crossing": "Las dos líneas se cruzan en torno a los {n} años.",
    "portfolio.switch.race_desc_no_crossing": "Las dos líneas no se cruzan dentro de esta ventana de {years} años.",
    "portfolio.switch.flags_title": "Cosas que vale la pena revisar antes de leer el veredicto",
    "portfolio.switch.flag_concentration": (
        "Comprar toda la posición haría que {ticker} fuera ≈{pct}% del valor de la cartera - "
        "por encima del nivel del {threshold}% que esta pestaña marca como concentrado."
    ),
    "portfolio.switch.flag_correlation": (
        "El historial de precios de {ticker} está muy correlacionado ({corr}) con el resto de "
        "la cartera - puede aportar menos diversificación de lo que parece."
    ),
    "portfolio.switch.flag_stale_a": "Los datos de {ticker} podrían estar desactualizados - {detail}.",
    "portfolio.switch.flag_stale_b": "Los datos de {ticker} podrían estar desactualizados - {detail}.",
    "portfolio.switch.flag_terminated": (
        "La investigación de {ticker} se terminó{reason} - consulta la página de Investigación "
        "antes de tratar su valor razonable como vigente."
    ),
    "portfolio.switch.trim_title": "O recorta en lugar de cambiar del todo",
    "portfolio.switch.trim_caption": (
        "Mueve solo parte de la posición de {from_ticker} hacia {to_ticker} en lugar de toda - "
        "la comisión es una tarifa fija en cualquier caso, así que un recorte pequeño paga "
        "proporcionalmente más de ella."
    ),
    "portfolio.switch.trim_slider": "Fracción de {ticker} a mover",
    "portfolio.switch.trim_toll_line": "Peaje de este recorte: A\\${toll} ({pct}% del monto recortado)",
    "portfolio.switch.trim_blended_return": "Rendimiento implícito combinado tras el recorte: ≈{pct}%/año",
    "portfolio.switch.trim_sim_title": "Rango simulado a 1 año tras el recorte",
    "portfolio.switch.trim_sim_unavailable": "Aún no hay suficiente historial de precios compartido para simular este recorte.",
    "portfolio.switch.trim_range_col_keep": "Conservar todo",
    "portfolio.switch.trim_range_col_partial": "Vender {pct}%",
    "portfolio.switch.trim_range_col_full": "Vender todo",
    "portfolio.switch.trim_range_line": "{p5} ─ mediana {p50} ─ {p95}",
    "portfolio.switch.trim_range_caption": (
        "El rango sombreado es el rango simulado a un año; no es una predicción."
    ),
    "portfolio.switch.trim_range_unavailable": "datos insuficientes",
    "portfolio.switch.quickpick_research_label": "\U0001F4DA Tu investigación",
    "portfolio.switch.quickpick_scorers_label": "\U0001F319 Los mejores Value Scorers de anoche",
    "portfolio.switch.chart_bridge_title": "La aritmética del veredicto, de un vistazo",
    "portfolio.switch.chart_bridge_xaxis": "Rendimiento implícito, por año",
    "portfolio.switch.chart_bridge_row_candidate": "{ticker} (el candidato)",
    "portfolio.switch.chart_bridge_row_incumbent": "{ticker} (lo que tienes)",
    "portfolio.switch.chart_bridge_row_toll": "El peaje",
    "portfolio.switch.chart_bridge_row_net": "NETO",
    "portfolio.switch.chart_bridge_all_negative_footnote": (
        "todo lo que está por debajo de la línea del 0% juega en contra del cambio — "
        "este recorrido nunca sube por encima de ella"
    ),
    "portfolio.switch.chart_bridge_text_desc": (
        "Comienza en {t1}%. Tras mantener, {t2}%. Tras el peaje, {t3}%. NETO {net}%/año."
    ),
    "portfolio.switch.chart_crossover_xaxis": "Precio de la acción de {ticker}",
    "portfolio.switch.chart_crossover_yaxis": "Rendimiento neto, por año (tras el peaje)",
    "portfolio.switch.chart_crossover_flip_label": "cambia en ≈{price}",
    "portfolio.switch.chart_crossover_today_label": "precio de hoy",
    "portfolio.switch.chart_crossover_legend": "Neto %/año si {ticker} cotizara aquí",
    "portfolio.switch.chart_crossover_zone_keep": "MANTENER {ticker} GANA",
    "portfolio.switch.chart_crossover_zone_switch": "EL CAMBIO COMPENSA",
    "portfolio.switch.chart_crossover_cushion_above": "${diff} de margen (−{pct}%)",
    "portfolio.switch.chart_crossover_cushion_below": "${diff} por debajo del cruce (+{pct}% para compensar)",
    "portfolio.switch.chart_crossover_caption": (
        "Si {ticker} cayera por debajo de ≈${flip} (unos {pct}% por debajo de hoy), su propio "
        "recorrido hasta tu valor razonable sería lo bastante grande como para que cambiar ya "
        "no compense. A la derecha de la línea blanca, el cambio ya cubre su peaje."
    ),
    "portfolio.switch.chart_crossover_formula": (
        "El precio de cruce resuelve expected_rerating_return(P, valor razonable, años) = el "
        "rendimiento implícito del candidato menos el peaje anualizado de hoy: P = valor "
        "razonable ÷ (1 + rendimiento objetivo) ^ años. A la izquierda de la línea blanca, el "
        "propio recorrido de {ticker} hacia tu valor razonable supera lo que el cambio "
        "obtendría tras su peaje; a la derecha, gana el cambio."
    ),
    "portfolio.switch.chart_trim_title": "Rendimiento combinado al recortar",
    "portfolio.switch.chart_trim_xaxis": "Fracción vendida, %",
    "portfolio.switch.chart_trim_yaxis": "Rendimiento implícito combinado, %/año",
    "portfolio.switch.chart_trim_keep_label": "conservar todo",
    "portfolio.switch.chart_trim_full_label": "vender el 100%",

    "research.kicker": "INVESTIGACIÓN RATIONAL COMPOUNDER",
    "research.not_ready": (
        "Los datos de investigación hecha a mano se están reconstruyendo "
        "- vuelve en breve."
    ),
    "research.shelf_title": "Investigación hecha a mano, una empresa a la vez",
    "research.shelf_positioning": (
        "Cada empresa de abajo tiene una valoración y una tesis completas, "
        "escritas a mano - no es un filtro ni una puntuación: análisis real, "
        "actualizado a medida que cambia el negocio subyacente."
    ),
    "research.housekeeping_snapshot": "Datos de: actual ({date})",
    "research.housekeeping_prioritise": (
        "¿Quieres que priorice una acción? Dilo con el botón de Comentarios "
        "de arriba."
    ),
    "research.rebuild_history_link": "Ver el historial de actualizaciones del modelo →",
    "research.card_sections_verdict": "{count}/{total} secciones · veredicto escrito ✓",
    "research.card_sections_no_verdict": "{count}/{total} secciones · investigación en curso",
    "research.card_sections_terminated": "{count}/{total} secciones · detenida",
    "research.card_updated": "Actualizado el {date}",
    "research.card_position_held": "En cartera",
    "research.card_position_none": "Sin posición",
    "research.card_cta": "Ver investigación →",
    "research.card_more": "… más",
    "research.card_less": "menos",
    "research.back_to_shelf": "← Todas las empresas",
    "research.state2_caption": "Libro de trabajo: {date}",
    "research.deep_dive_xlink": "Abrir el Deep Dive automático →",
    "research.verdict_label": "El veredicto del autor",
    "research.no_verdict_text": "Todavía no hay un veredicto escrito para esta empresa.",
    "research.key_number_price": "Precio",
    "research.key_number_margin_of_safety": "Margen de seguridad",
    "research.key_number_roic": "ROIC",
    "research.key_number_roic_vs_wacc": "ROIC vs WACC",
    # Mega-batch Part 12
    "research.terminated_badge": "⛔ Investigación terminada",
    "research.terminated_fallback_reason": (
        "Investigación detenida — ver las secciones para lo que se completó."
    ),
    # TASK 112 - ES DRAFT, mirrors the EN block 1:1.
    "exit.watchlist_title": "Lista de salida",
    "exit.watchlist_caption": "solo tú puedes ver esto · precios del escaneo de anoche (en vivo donde no se escaneó)",
    "exit.price_live_marker": "en vivo",
    "exit.unit.div100": "precio ÷100 (peniques/libras)",
    "exit.unit.mul100": "precio ×100 (peniques/libras)",
    "exit.archived": "Versión archivada ({label}): la calificación, el DCF y la fecha de carga son los de esa versión; el precio es el de hoy.",
    "exit.filter.all": "Todas ({n})",
    "exit.filter.near": "Acercándose + zona de salida ({n})",
    "exit.filter.empty": "Ninguna empresa se está acercando a su precio de salida.",
    "exit.col.company": "Empresa",
    "exit.col.grade": "Calificación",
    "exit.col.dcf": "DCF",
    "exit.col.exit": "Precio de salida",
    "exit.col.price": "Precio",
    "exit.col.rise": "Alza hasta la salida",
    "exit.col.status": "Estado",
    "exit.status.far": "Lejos",
    "exit.status.approaching": "Acercándose",
    "exit.status.exit_zone": "Zona de salida",
    "exit.status.stale": "Desactualizada",
    "exit.status.no_price": "Sin precio",
    "exit.status.no_dcf": "Sin DCF",
    "exit.status.set_grade": "Falta calificación",
    "exit.action.stale": "actualiza la investigación de esta empresa",
    "exit.action.no_price": "precio actual no disponible en este momento",
    "exit.action.no_dcf": "DCF no disponible",
    "exit.action.set_grade": "asigna una calificación para ver un precio de salida",
    "exit.grade.A": "maravillosa",
    "exit.grade.B": "buena",
    "exit.grade.C": "ordinaria/cíclica",
    "exit.headline": "Salida {price} · {grade} ({word}) {multiple}× DCF",
    "exit.headline_none": "Punto de salida",
    "exit.date_unknown": "fecha de carga desconocida",
    "exit.file_unknown": "archivo sin nombre",
    "exit.tile.dcf": "Valor DCF",
    "exit.tile.price_vs_dcf": "Precio vs DCF",
    "exit.tile.rise": "Alza hasta la salida",
    "exit.tile.approach_from": "Acercándose desde",
    "exit.scale.price": "Precio",
    "exit.scale.dcf": "DCF",
    "exit.scale.approaching": "Acercándose",
    "exit.scale.exit": "Salida",
    "exit.guide": (
        "A Maravillosa (ventaja duradera, largo recorrido) 2.0× · B Buena (ventaja más débil o cíclica) 1.5× · "
        "C Ordinaria/cíclica 1.0× · Salida = DCF × múltiplo · Lejos <90% · Acercándose 90–100% · "
        "Zona de salida ≥ salida: considera reducir · Desactualizada: empresa sin actualizar en 12 meses"
    ),
    # 📰 Pestaña de Noticias - ES DRAFT, not professionally reviewed (same
    # convention as every other ES batch in this file - see the module
    # docstring). Mirrors the EN block above 1:1; never uses the word
    # "puntuación"/"puntaje" ("score") for the same reason the EN copy
    # never uses "score".
    "compounder.news.tab_label": "\U0001F4F0 Noticias",
    "compounder.news.group_positive": "Positivo",
    "compounder.news.group_neutral": "Neutro",
    "compounder.news.group_negative": "Negativo",
    "compounder.news.tone_negative": "Negativo",
    "compounder.news.tone_leans_negative": "Tendencia negativa",
    "compounder.news.tone_neutral": "Neutro",
    "compounder.news.tone_leans_positive": "Tendencia positiva",
    "compounder.news.tone_positive": "Positivo",
    "compounder.news.dial_prefix": "TONO DE NOTICIAS · 30d ·",
    "compounder.news.disclaimer": (
        "Lectura automática del lenguaje de los titulares — describe los "
        "titulares, no la empresa, y no es un consejo."
    ),
    "compounder.news.no_headlines": (
        "No se encontraron titulares recientes de {ticker} en los "
        "últimos 30 días."
    ),
    "compounder.news.headline_count": "{n} titulares en los últimos 30 días",
    "compounder.news.info_button": "ⓘ",
    "compounder.news.info_text": (
        "Cada titular se valora en una escala de −2 a +2 según su "
        "lectura de gravedad automática (que amenaza la tesis −2, "
        "material o temporal −1, sin señal clara 0, positivo +2). La "
        "aguja del indicador se sitúa en el promedio simple de esos "
        "valores de todos los titulares sobre esta empresa en los "
        "últimos 30 días — un grupo mayor de un tono la desplaza más en "
        "esa dirección — agrupado de nuevo en los cinco niveles "
        "anteriores. Los titulares considerados no relacionados con la "
        "empresa nunca se cuentan."
    ),
    # Pestaña Costo de Operar (Commit 3, 23 Sep 2026, solicitado por el
    # propietario) - ver el bloque EN paralelo para el contexto completo.
    "compounder.trading_cost.tab_label": "\U0001F4B1 Costo de Operar",
    "compounder.trading_cost.why_matters": (
        "El spread entre compra y venta es un costo real de operar, "
        "además de cualquier comisión — un spread más amplio significa "
        "una brecha mayor entre lo que pagarías al comprar y lo que "
        "recibirías al vender de inmediato."
    ),
    # Sección 1 — medidores del encabezado (rediseño, sep 2026).
    "compounder.trading_cost.meter_recorded_label": "Spread — registrado",
    "compounder.trading_cost.meter_recorded_caption": "último registro: {datetime}",
    "compounder.trading_cost.meter_recorded_comment": (
        "Promedio de los spreads reales de compra/venta que este sitio "
        "ha registrado en horario de mercado para esta acción, como "
        "porcentaje del precio medio. Se registra una vez por día de "
        "mercado, entre la 1pm y las 4pm hora local del mercado, solo "
        "cuando el mercado está confirmado abierto con volumen real y "
        "la cotización no está congelada respecto a la anterior — un "
        "día rechazado o feriado se omite, nunca se rellena con una "
        "estimación."
    ),
    "compounder.trading_cost.meter_estimate_secondary_label": "estimación del modelo · para comparar",
    "compounder.trading_cost.meter_tracking_line": "diferencia de {offset} vs. lo medido",
    "compounder.trading_cost.meter_recorded_progress": "{count} de {min_count} sesiones registradas hasta ahora",
    "compounder.trading_cost.meter_band_tight": "Ajustado",
    "compounder.trading_cost.meter_band_noticeable": "Notable",
    "compounder.trading_cost.meter_band_wide": "Amplio",
    "compounder.trading_cost.tile_spread_estimated": "Spread estimado (30d)",
    "compounder.trading_cost.tile_spread_estimated_comment": (
        "Promedio de la estimación Corwin & Schultz (2012) del spread "
        "en los últimos 30 días — cada cifra diaria se calcula a "
        "partir de ese día y el anterior, solo con el precio, sin "
        "datos de compra/venta, por lo que cubre todos los días, "
        "incluso antes de que comenzara el registro real."
    ),
    "compounder.trading_cost.bid_ask_now_snapshot_label": "registrado {datetime}",
    "compounder.trading_cost.bid_ask_now_snapshot_label_alpaca": "registrado via Alpaca IEX, {datetime}",
    "compounder.trading_cost.bid_ask_now_stale_label": "último registro: {date}",
    "compounder.trading_cost.bid_ask_now_no_data": "Aún no hay captura registrada",
    "compounder.trading_cost.recording_status_not_yet_sampled": (
        "Está en el conjunto de registro, pero aún no se ha muestreado — "
        "las capturas reales siguen un calendario rotativo (alrededor de "
        "1 día de operaciones de cada 5, a media sesión), así que no hay "
        "una fecha fija; la rotación cambia según el nivel de esta acción."
    ),
    "compounder.trading_cost.recording_status_rejected": (
        "Se intentó capturar, pero la cotización no pasó el control de "
        "calidad ({reason}) — aún no hay una lectura utilizable. Se "
        "reintenta en la próxima pasada programada."
    ),
    "compounder.trading_cost.reject_reason_label.rejected_missing_or_nonpositive": "no se recibió una compra/venta utilizable",
    "compounder.trading_cost.reject_reason_label.rejected_ask_le_bid": "el precio de venta no fue mayor que el de compra",
    "compounder.trading_cost.reject_reason_label.rejected_wide_spread": "el spread parecía implausiblemente amplio",
    "compounder.trading_cost.reject_reason_label.rejected_price_off_mid": "el último precio estaba demasiado lejos de la cotización",
    "compounder.trading_cost.reject_reason_label.rejected_market_not_regular": "el mercado no estaba en sesión regular al muestrear",
    "compounder.trading_cost.reject_reason_label.rejected_no_volume": "sin señal de volumen operado",
    "compounder.trading_cost.reject_reason_label.rejected_frozen_quote": "la cotización parecía congelada, sin cambios respecto a la anterior",

    # Sección 2 — "Lo que te cuesta cruzar el spread" (Opción B).
    "compounder.trading_cost.cost_heading": "Lo que te cuesta cruzar el spread",
    "compounder.trading_cost.cost_headline": (
        "Cruzar el spread cuesta aproximadamente {amount} por lado "
        "en una orden de {order} de {ticker}."
    ),
    "compounder.trading_cost.cost_card_title": "orden de {order}",
    "compounder.trading_cost.cost_card_each_way": "{amount} por lado",
    "compounder.trading_cost.cost_card_detail": (
        "ida y vuelta {round_trip} · {multiple_span} la comisión típica ({brokerage})"
    ),
    "compounder.trading_cost.cost_source_recorded": "el spread registrado",
    "compounder.trading_cost.cost_source_estimated": "el spread estimado (promedio de {days} días)",
    "compounder.trading_cost.cost_tip": (
        "\U0001F4A1 Una orden límite al precio medio ({mid}) — en lugar de "
        "tomar el precio de venta — reduciría aproximadamente a la mitad "
        "este costo si se ejecuta. En acciones poco líquidas, la "
        "paciencia es un descuento en comisiones. Cálculos descritos a "
        "partir de {source}, no una recomendación."
    ),
    "compounder.trading_cost.cost_caption_suffix": (
        "asume ejecución al precio de compra/venta; el resultado real varía "
        "según el tamaño de la orden y la profundidad del mercado."
    ),
    "compounder.trading_cost.cost_no_data": (
        "Aún no hay spread disponible para calcular una orden de {ticker}."
    ),

    # Sección 3 — "Compra/venta ahora" (Opción A + Opción C).
    "compounder.trading_cost.bid_ask_now_title": "Compra/venta ahora",
    "compounder.trading_cost.rail_bid_label": "COMPRA — el vendedor recibe",
    "compounder.trading_cost.rail_ask_label": "VENTA — el comprador paga",
    "compounder.trading_cost.rail_last_label": "última operación",
    "compounder.trading_cost.rail_spread_label": "spread",
    "compounder.trading_cost.rail_not_live_note": "una muestra por día de mercado — no es una cotización en vivo.",
    "compounder.trading_cost.chip_tight": "SPREAD AJUSTADO",
    "compounder.trading_cost.chip_noticeable": "SPREAD NOTABLE",
    "compounder.trading_cost.chip_wide": "SPREAD AMPLIO",
    "compounder.trading_cost.tile_bid": "Compra",
    "compounder.trading_cost.tile_ask": "Venta",
    "compounder.trading_cost.tile_mid": "Medio",
    "compounder.trading_cost.tile_spread_dollar": "Spread",
    "compounder.trading_cost.tile_spread_pct": "Spread %",

    # Sección 4 — gráfico histórico: hecho vs. estimación por forma y
    # textura, nunca solo por color (gramática del mock recorded_vs_
    # estimated).
    "compounder.trading_cost.chart_spread_title": "Spread, % del precio",
    "compounder.trading_cost.legend_estimated": "Estimado — promedio móvil de 10 días",
    "compounder.trading_cost.legend_recorded": "Registrado — medido en sesión",
    "compounder.trading_cost.recording_began_zone_label": "REGISTRO INICIADO {date}",
    "compounder.trading_cost.wide_threshold_label": "Amplio, por encima de 1.5%",
    "compounder.trading_cost.hover_both": "registrado {recorded}% ({time}) · prom. 10 días {estimated}% · diferencia {gap}pt",
    "compounder.trading_cost.hover_recorded_only": "registrado {recorded}% ({time})",
    "compounder.trading_cost.hover_estimated_only": "prom. 10 días {estimated}%",
    "compounder.trading_cost.chart_description": (
        "La línea brillante y rellena es el promedio móvil de 10 días "
        "de negociación del spread estimado diario, calculado solo a "
        "partir del precio - más suave que un solo día, que el "
        "estimador de Corwin-Schultz puede reportar genuinamente como "
        "0% en un día en el que no detectó ninguna señal real de "
        "spread (una lectura real, nunca un hueco que no pudo llenar). "
        "Los puntos sólidos y brillantes con anillo oscuro son spreads "
        "realmente registrados, siempre dibujados sobre la línea. La "
        "zona con tinte suave marca el período desde que comenzó el "
        "registro — un día dentro de esa zona sin punto simplemente no "
        "se muestreó ese día (rechazado, feriado o una falla), nunca "
        "se rellena con una estimación en lugar de una cotización "
        "real. La línea punteada marca el umbral de spread amplio."
    ),
    "compounder.trading_cost.chart_zero_note": (
        "Un día con 0% significa que el estimador no detectó ninguna "
        "señal de spread ese día — no es una lectura faltante."
    ),

    # Sección 5 — tabla día a día (estructura sin cambios).
    "compounder.trading_cost.table_title": "Día a día",
    "compounder.trading_cost.table_col_date": "Fecha",
    "compounder.trading_cost.table_col_close": "Cierre",
    "compounder.trading_cost.table_col_recorded_bid": "Compra registrada",
    "compounder.trading_cost.table_col_recorded_ask": "Venta registrada",
    "compounder.trading_cost.table_col_recorded_spread": "Spread registrado %",
    "compounder.trading_cost.table_col_estimated_spread": "Spread estimado %",
    "compounder.trading_cost.footnote": (
        "Los spreads estimados usan el método de máximos-mínimos de "
        "Corwin & Schultz (2012) y son aproximados, no una cotización "
        "real. Los spreads registrados (puntos) son cotizaciones reales "
        "de compra/venta en horario de mercado, tomadas una vez al día "
        "— nunca una captura fuera de horario. Ninguna de las dos cifras "
        "incluye comisiones, impacto de mercado de una orden grande, ni "
        "operaciones fuera del mercado."
    ),
    "compounder.trading_cost.no_price_data": (
        "No hay historial de precios disponible para {ticker} en este momento."
    ),
    "compounder.trading_cost.not_in_roster_note": (
        "Esta acción no está en el conjunto de registro diario de compra/"
        "venta — las cifras aquí son estimaciones del modelo a partir de "
        "sus precios diarios."
    ),
    # Acciones en circulación por año (TASK 102 Part B, correcciones de
    # revisión, 18 Dic 2026, indicadas por el Director) - pestaña
    # Tendencias de Resultados, solo páginas en vivo.
    "compounder.earnings_trends.shares_outstanding_title": "Acciones en circulación por año",
    "compounder.earnings_trends.shares_outstanding_yaxis": "Acciones",
    "compounder.earnings_trends.shares_outstanding_dilution": "Dilución: {pct}% CAGR",
    "compounder.earnings_trends.shares_outstanding_buybacks": "Recompras: {pct}% CAGR",
    "compounder.earnings_trends.shares_outstanding_flat": "Estable: ~0% CAGR",
    "compounder.earnings_trends.shares_outstanding_average": "Promedio {value}",
    "compounder.earnings_trends.shares_outstanding_large_change": (
        "Cambio grande en el número de acciones, revise si hubo una "
        "fusión, una nueva cotización o una ampliación de capital"
    ),
    # Descripción de la empresa (17 Sep 2026) - ES DRAFT, not
    # professionally reviewed (same convention as every other ES batch
    # in this file). The company summary text itself is never
    # translated (see dd.about.provenance / provenance_es_suffix in the
    # EN dict) - only this short UI chrome is localized here.
    "dd.about.more": "más",
    "dd.about.heading": "Sobre {name}",
    "dd.about.fact_sector": "Sector",
    "dd.about.fact_industry": "Industria",
    "dd.about.fact_employees": "Empleados",
    "dd.about.fact_hq": "Sede",
    "dd.about.fact_website": "Sitio web",

    # SEO Commit E (18 Sep 2026) - ES drafts, not professionally reviewed
    # (same convention as every other ES batch in this file); flagged in
    # the report. Mirrors the EN block key-for-key. "Value Score" ->
    # "Puntaje Value" (established term used throughout this file);
    # {valuation} stays whatever engine-output word snapshot_render.py
    # passes in, untranslated either way - see the EN block's own
    # comment for why.
    "snapshot.not_trading_banner": "No cotiza actualmente — último precio {date}. Esta acción podría estar deslistada, suspendida o fusionada; las cifras de valoración se suprimen hasta que vuelva a cotizar.",
    "snapshot.not_trading_banner_no_date": "No cotiza actualmente. Esta acción podría estar deslistada, suspendida o fusionada; las cifras de valoración se suprimen hasta que vuelva a cotizar.",
    "snapshot.faq.heading": "Preguntas frecuentes",
    "snapshot.faq.disclaimer": "Este es un cálculo descrito a partir de datos públicos, no una recomendación.",
    "snapshot.faq.undervalued_q": "¿Está {ticker} infravalorada?",
    "snapshot.faq.undervalued_a": (
        "A fecha de {date}, {ticker} cotiza a {price} frente a un valor "
        "intrínseco calculado de {intrinsic} ({mos} de margen de seguridad) "
        "- la etiqueta de valoración de StocksDeepDive para esto es {valuation}."
    ),
    "snapshot.faq.value_score_q": "¿Cuál es el Puntaje Value de {company}?",
    "snapshot.faq.value_score_a": (
        "El Puntaje Value de {company} es {score} a fecha de {date} - combina "
        "valor, calidad, psicología de la multitud y atención del mercado en un solo número."
    ),
    "snapshot.faq.dividend_q": "¿{ticker} paga dividendos?",
    "snapshot.faq.dividend_a_with_yield": (
        "Sí - el dividendo de los últimos doce meses de {ticker} es {ttm}/acción, "
        "un rendimiento del {yield_pct}% al precio actual (a fecha de {date})."
    ),
    "snapshot.faq.dividend_a_no_yield": (
        "Sí - el dividendo de los últimos doce meses de {ticker} es {ttm}/acción (a fecha de {date})."
    ),
    "snapshot.faq.about_q": "¿A qué se dedica {company}?",
    "snapshot.faq.about_a": "{sentence} ({provenance})",
    "snapshot.faq.about_provenance": (
        "perfil propio de la empresa vía el proveedor de datos, mostrado tal "
        "como fue publicado (en inglés) - no escrito ni respaldado por este sitio"
    ),

    # Top 100 - ES DRAFT, not professionally reviewed (same convention
    # as every other ES batch in this file).
    "nav.top100": "\U0001F3C6 Top 200",
    "nav.currency_risk": "\U0001F4B1 Riesgo cambiario",
    "top100.subtitle": (
        "Las puntuaciones cualitativas y los escenarios de inversión son "
        "generados por Claude ({model}, {date}) - juicios analíticos "
        "subjetivos mostrados para tu evaluación; nunca alteran las "
        "puntuaciones propias del sitio; cribado descrito, no un consejo."
    ),
    "top100.ranking_caption": (
        "Clasificado por calidad del negocio (Puntaje de Investigación). "
        "El precio solo entra a través del Margen de seguridad de cada "
        "tarjeta - el #1 es el negocio más sólido, no la acción más barata."
    ),
    "top100.methodology_heading": "Metodología",
    "top100.methodology_pipeline": (
        "**Dos etapas.** Los números eligen a las 200; solo el análisis "
        "las ordena; el precio ordena, nunca puntúa. La selección y el "
        "Value Score son aritmética pura sobre los datos fundamentales "
        "ya escaneados por este sitio - ningún juicio de IA interviene "
        "en qué 200 empresas forman el conjunto. El orden DENTRO de ese "
        "conjunto (la Puntuación de Investigación, y qué nombres "
        "aparecen en las pestañas Top 20) se basa únicamente en el "
        "análisis cualitativo de Claude; el precio (margen de "
        "seguridad, Value Score) nunca entra en ese número - es una "
        "opción de orden en su lugar, ver más abajo."
    ),
    "top100.methodology_body": (
        "**Selección.** Después del escaneo nocturno, se combinan las filas de "
        "cada universo público guardado (la cola de importación de CSV de "
        "TradingView nunca se incluye), se eliminan duplicados por acción "
        "conservando el Value Score más alto de cada una, y se conservan las "
        "200 primeras.\n\n"
        "**Puntuación por IA.** Cada empresa es evaluada por Claude en diez "
        "dimensiones analíticas - exposición a la IA, posición competitiva, "
        "regulatorio y legal, concentración de clientes, poder de fijación "
        "de precios y traspaso de costos, calidad contable, balance y "
        "cargos fijos, calidad de la gestión, asignación de capital y "
        "margen de reinversión - cada una un número entero de 1 a 5 (5 "
        "siempre es el resultado bueno para quien mantiene la acción) más "
        "una justificación de una línea que indica su período de "
        "referencia. Una dimensión sobre la que el modelo no tiene "
        "conocimiento confiable y público se deja en blanco (nulo), nunca "
        "se adivina con un valor medio; tres o más dimensiones en blanco y "
        "la empresa se marca como NO EVALUADA en lugar de puntuarse. "
        "Claude también escribe una \"inversión\" de una línea - el "
        "escenario individual más plausible que podría dañar seriamente a "
        "la empresa, más una severidad de 1 a 5 - puramente descriptiva, "
        "sin ningún efecto sobre ninguna puntuación u orden.\n\n"
        "**Puntuación de Investigación.** Calculada con aritmética simple, "
        "nunca por el modelo: solo las diez dimensiones evaluadas por IA, "
        "ponderadas como se indica abajo, sumadas y reescaladas a una "
        "escala de 0 a 100 para que el número se lea en la misma escala "
        "que el resto de la página. El margen de seguridad no aporta "
        "nada a este número - el MOS ya decide qué empresas entran al "
        "conjunto (a través del Value Score), así que incorporarlo "
        "también en la Puntuación de Investigación contaría dos veces la "
        "valoración y dejaría que el movimiento diario del precio "
        "distorsionara lo que debe ser una lectura pura del negocio. El "
        "MOS se sigue mostrando en cada fila como información, y es su "
        "propia opción de orden más abajo (\"Mejor valor hoy\").\n\n"
        "**Caché y periodicidad.** Una puntuación se guarda en caché por "
        "acción, modelo y versión de rúbrica, y se vuelve a leer cada "
        "vez que la empresa publica nuevos resultados - y al menos cada "
        "~6 meses aunque no los publique - o bajo demanda mediante el "
        "botón \"actualizar todo\" del propietario más abajo; solo las "
        "empresas nuevas y las que tienen resultados nuevos que leer se "
        "envían a la API en una noche normal (con un límite de 120 por "
        "noche). La puntuación se ejecuta a través de la API por lotes "
        "de Anthropic, y para reducir el costo, las empresas se evalúan "
        "en grupos pequeños en lugar de una por una - cada empresa "
        "sigue siendo puntuada de forma independiente dentro de su grupo."
    ),
    "top100.methodology_decircularisation": (
        "**Nunca contado dos veces.** Este sitio calcula por separado un "
        "factor de Calidad puramente numérico directamente a partir de "
        "datos financieros públicos - retorno sobre el patrimonio, margen "
        "de beneficio neto, retorno sobre el capital invertido, "
        "crecimiento de ingresos, crecimiento de beneficios, flujo de "
        "caja libre y el ratio deuda-patrimonio. A Claude se le instruye "
        "explícitamente para aportar un juicio que esa canalización "
        "numérica no puede ver, nunca para repetir lo que ya mide: "
        "posición competitiva nunca vuelve a puntuar la rentabilidad "
        "absoluta (solo la durabilidad de una ventaja frente a "
        "competidores nombrados); poder de fijación de precios nunca "
        "vuelve a puntuar el margen actual (solo la capacidad futura de "
        "defenderlo); balance y cargos fijos nunca vuelve a puntuar el "
        "ratio deuda-patrimonio en bruto (solo el muro de vencimientos, "
        "la cobertura y la rigidez de costos fijos); asignación de "
        "capital nunca vuelve a puntuar el nivel actual de retorno sobre "
        "el capital (solo las decisiones de despliegue incremental); "
        "margen de reinversión nunca vuelve a puntuar la tasa de "
        "crecimiento reciente (solo cuánto margen queda hacia adelante)."
    ),
    "top100.methodology_headwind": (
        "**Viento en contra vs inversión.** Dos preguntas distintas, "
        "fáciles de confundir: la inversión es hipotética - el "
        "escenario individual más plausible que PODRÍA dañar "
        "seriamente a la empresa. El viento en contra actual es "
        "presente y factual - la razón real y vigente por la que el "
        "mercado está descontando la acción ahora mismo (demanda, "
        "márgenes, competencia, regulación, sentimiento), a la fecha "
        "de análisis que se muestra en la propia línea. Se actualiza "
        "cuando la empresa publica nuevos resultados - y al menos cada "
        "~6 meses - junto con el resto de la puntuación, nunca en vivo; "
        "\"sin viento en contra claramente identificable\" es una "
        "respuesta honesta y permitida, y simplemente no muestra línea."
    ),
    "top100.headwind_label": "Viento en contra actual:",
    "top100.headwind_date_caption": "leído {date}",
    "top100.methodology_weights_heading": "Ponderaciones de la Puntuación de Investigación (sobre 100)",
    "top100.sort_heading": "Opciones de orden",
    "top100.sort_label": "Ordenar por:",
    "top100.sort_option_research": "Puntuación de Investigación",
    "top100.sort_option_value_today": "Mejor valor hoy",
    "top100.sort_option_value_score": "Value Score",
    "top100.sort_option_severity": "Severidad de inversión",
    "top100.sort_caption_research": "la lectura analítica de diez dimensiones de Claude, de mayor a menor.",
    "top100.sort_caption_value_today": "solo empresas evaluadas con 70+, de más barata a más cara",
    "top100.sort_caption_value_score": "el orden numérico propio del sitio, sin cambios.",
    "top100.sort_caption_severity": "primero los escenarios más graves.",
    "top100.col_severity": "Severidad de inversión",
    "top100.methodology_au_extension": (
        "**Top 20 · Australia** siempre presenta veinte completas: cuando "
        "las 200 globales por sí solas tienen menos de 20 australianas, se "
        "agregan las siguientes mejores empresas ASX por Value Score como "
        "una \"extensión ASX\" y se puntúan de forma idéntica - aparecen "
        "SOLO en esa pestaña, y nunca afectan las 200 completas, el Top 20 "
        "· Mixto, el Top 20 · EE. UU. ni ninguna otra lista de este sitio."
    ),
    "top100.no_data": "Aún no se ha ejecutado ninguna selección del Top 200 - vuelve a mirar después del próximo escaneo nocturno.",
    "top100.currency_banner": (
        "{count} de estas {total} empresas cotizan en USD. En 5 años, el "
        "movimiento cambiario puede importar más para un retorno en AUD que "
        "la acción elegida - eso es una cuestión de tamaño de posición, no de "
        "calidad, y nunca forma parte de la Puntuación de Investigación anterior. "
        "[\U0001F4B1 Ver cuánto riesgo cambiario implica eso →](/currency-risk)"
    ),
    "top100.changes_heading": "Qué cambió desde la última selección",
    "top100.changes_none": "Sin cambios desde la última selección.",
    "top100.changes_option_top200": "Top 200",
    "top100.changes_rs_awaiting_second_run": "Los cambios se muestran después de la segunda ejecución nocturna.",
    # Top 100 Commit 5 (25 Sep 2026, owner-reported, industry mock):
    # matches the EN keys above.
    "top100.changes_strip_new_label": "▲ Nuevas ({n})",
    "top100.changes_strip_dropped_label": "▼ Salieron ({n})",
    "top100.changes_strip_awaiting_label": "⏳ Esperando primera puntuación ({n})",
    "top100.changes_strip_not_rated_label": "◇ No evaluadas ({n})",
    # TASK 83 (Director-directed, 28 Nov 2026, CIG case): see the EN
    # key's own comment - the literal "200" stays in the static text.
    "top100.changes_strip_reason_cutoff": (
        "Value Score {score} — por debajo del corte del top 200 de esta noche ({cutoff})"
    ),
    "top100.changes_strip_reason_new": (
        "Value Score {score} — por encima del corte de esta noche de {cutoff} ({gap})"
    ),
    "top100.changes_strip_reason_new_unknown": "Entró al Top 200 esta noche",
    "top100.changes_strip_reason_cutoff_unknown": (
        "sigue escaneada, pero su Value Score quedó fuera del top 200"
    ),
    "top100.changes_strip_reason_excluded": "excluida por: {rule}",
    "top100.changes_strip_reason_delisted": "ya no aparece en ningún universo escaneado",
    "top100.exclude_rule_stale": "no cotiza actualmente",
    "top100.exclude_rule_dcf_unreliable": "valoración DCF poco confiable",
    "top100.exclude_rule_fund": "fondo o trust de inversión",
    "top100.exclude_rule_fallback_financials": "datos financieros de respaldo",
    "top100.exclude_rule_dedupe": "cotización duplicada de otro ticker ya en el pool",
    "top100.changes_strip_awaiting_tooltip": (
        "estaría en el top 20 por Value Score — se puntúa en cuanto lleva "
        "{n} noches consecutivas con un puesto en el pool"
    ),
    "top100.changes_strip_caption": (
        "pase el cursor para ver los motivos · las nuevas se puntúan en "
        "cuanto llevan {n} noches consecutivas con un puesto en el pool "
        "· las empresas que salieron conservan su puntuación guardada "
        "hasta sus próximos resultados."
    ),
    "top100.tab_mixed": "Top 20 · Mixto",
    "top100.tab_au": "Top 20 · Australia",
    "top100.tab_us": "Top 20 · EE. UU.",
    "top100.tab_us_foreign": "Top 20 · Extranjeras en EE. UU.",
    "top100.tab_full": "Las 200",
    "top100.tab_near_cutoff": "Cerca del corte",
    "top100.near_cutoff_empty": "Hoy no hay empresas a menos de 2 puntos del corte.",
    "top100.near_cutoff_gap_chip": "-{gap} por debajo del corte",
    "top100.near_cutoff_compact_not_rated": "aún sin calificar",
    # TASK 85 (Director-directed, 1 Dec 2026) - ver la nota de la clave EN.
    "top100.tab_risk_reward": "Riesgo vs retorno",
    "top100.risk_reward_slope_label": "Pendiente del umbral (retorno requerido por punto de riesgo)",
    # TASK 86 (Director-directed, 1 Dec 2026) - ver la nota de la clave EN.
    "top100.risk_reward_floor_label": "Retorno mínimo (%, el piso fijo del umbral)",
    "top100.risk_reward_market_filter_label": "Mercado",
    "top100.risk_reward_sector_filter_label": "Sector",
    "top100.risk_reward_highlight_label": "Resaltar mis tenencias y lista de seguimiento",
    "top100.risk_reward_show_all_tickers_label": "Mostrar todos los tickers",
    "top100.risk_reward_tag_holding": "En cartera",
    "top100.risk_reward_tag_watchlist": "Lista de seguimiento",
    "top100.risk_reward_headwind_label": "Viento en contra",
    "top100.risk_reward_legend_member": "Mis tenencias/lista de seguimiento",
    "top100.risk_reward_table_heading": "Clasificadas por retorno sobre el umbral",
    "top100.risk_reward_table_more": "{n} más",
    "top100.risk_reward_col_rank": "Puesto",
    "top100.risk_reward_col_membership": "Etiqueta",
    "top100.risk_reward_col_upside": "% de retorno",
    "top100.risk_reward_col_hurdle": "% de umbral",
    "top100.risk_reward_col_above_by": "Por encima por (pts)",
    "top100.risk_reward_x_axis_short": "Riesgo",
    "top100.risk_reward_tile_above": "Por encima de la línea",
    "top100.risk_reward_tile_below": "Por debajo de la línea",
    "top100.risk_reward_tile_not_plotted": "No graficadas",
    "top100.risk_reward_empty": "Hoy no se pudo graficar ninguna empresa.",
    "top100.risk_reward_description": (
        "Gráfico de dispersión: cada punto es una empresa del Top 200. "
        "El eje x es el Riesgo del Negocio (0-100, más alto es más "
        "riesgoso), construido con una mezcla ponderada de varias de "
        "las calificaciones 1-5 que Claude ya asignó. El eje y es el "
        "porcentaje de retorno hasta el valor intrínseco. Una línea "
        "diagonal punteada marca el retorno requerido para un nivel "
        "de riesgo dado; un círculo verde en o por encima de la línea "
        "tiene suficiente retorno para su riesgo, un triángulo rojo "
        "por debajo no lo tiene. Las empresas con más de 200% de "
        "retorno se dibujan en ese límite, marcadas con un contorno "
        "blanco, para que un valor extremo no aplaste el resto del "
        "gráfico."
    ),
    "top100.risk_reward_excluded_heading": "No graficadas ({n})",
    "top100.risk_reward_x_axis": "Riesgo del Negocio (0-100, más alto = más riesgoso)",
    "top100.risk_reward_y_axis": "% de retorno hasta el valor intrínseco",
    "top100.risk_reward_legend_above": "Por encima del umbral (OK)",
    "top100.risk_reward_legend_below": "Por debajo del umbral (retorno insuficiente para el riesgo)",
    "top100.risk_reward_hurdle_label": "Línea de umbral",
    "top100.risk_reward_reason_missing_data": "falta precio o valor intrínseco",
    "top100.risk_reward_reason_dcf_unreliable": "valoración DCF poco confiable",
    "top100.risk_reward_reason_not_scored": "aún sin calificar",
    "top100.risk_reward_reason_not_rated": "No evaluada (sin puntuaciones por dimensión)",
    "top100.risk_reward_capped_suffix": "(real {pct}%, mostrado limitado a 200%)",
    "top100.tab_rising_stars": "Top 20 Estrellas en Ascenso",
    "top100.tab_temporary_setback": "Contratiempo temporal",
    "top100.rising_stars_caption": (
        "Empresas en crecimiento - más riesgo que el Top 200. No es una recomendación."
    ),
    "top100.rising_stars_building": "En construcción - primera lista tras la ejecución de esta noche.",
    "top100.rising_stars_run_date": "A fecha de {date}.",
    "top100.rising_stars_unavailable": "Estrellas en Ascenso no disponible temporalmente.",
    "top100.rising_stars_score_col": "Puntuación de Estrellas en Ascenso",
    "top100.rising_stars_col_revenue_growth": "Crecimiento de ingresos",
    "top100.rising_stars_col_gross_margin": "Margen bruto",
    "top100.rising_stars_col_owner_earnings": "Ganancias del propietario antes del crecimiento",
    "top100.rising_stars_col_op_margin": "Margen operativo actual vs hace 2 años",
    "top100.rising_stars_col_runway": "Autonomía de caja",
    "top100.rising_stars_col_iom": "Margen operativo incremental",
    "top100.rising_stars_col_dilution": "Dilución %/año",
    "top100.rising_stars_runway_fcf_plus": "FCF+",
    "top100.rising_stars_funnel_expander": "Embudo de filtros",
    "top100.rising_stars_funnel_heading": "Filtro",
    "top100.rising_stars_no_data_heading": "Sin datos, por filtro",
    "top100.rising_stars_no_no_data": "Ninguna.",
    "top100.rising_stars_no_data_label": "sin datos",
    "top100.rising_stars_awaiting_cap": "Esperando estados financieros (límite): {n}",
    "top100.rising_stars_near_misses_heading": "Casi lo logran (fallaron exactamente un filtro)",
    "top100.rising_stars_no_near_misses": "Ninguna.",
    "top100.rising_stars_gate_revenue_growth": "Crecimiento de ingresos",
    "top100.rising_stars_gate_gross_margin": "Margen bruto",
    "top100.rising_stars_gate_owner_earnings": "Ganancias del propietario antes del crecimiento",
    "top100.rising_stars_gate_capex_scaling": "Escalado del capex",
    "top100.rising_stars_gate_op_margin": "Mejora del margen operativo",
    "top100.rising_stars_gate_cash_runway": "Autonomía de caja",
    "top100.rising_stars_gate_dilution": "Dilución",
    "top100.rising_stars_gate_no_data": "Sin datos",
    "top100.rising_stars_not_yet_scored_heading": "Aún no evaluadas",
    "top100.rising_stars_not_yet_scored_caption": (
        "Estas empresas superaron todos los filtros de Rising Stars pero "
        "nuestro modelo de IA todavía no las ha evaluado."
    ),
    "top100.rising_stars_scoring_pending": "Evaluación pendiente",
    "top100.rising_stars_days_in_list": "{days} día(s) en la lista",
    "top100.col_ticker": "Ticker",
    "top100.col_company": "Empresa",
    "top100.col_reason": "Motivo",
    "top100.col_price": "Precio",
    "top100.col_intrinsic_value": "Valor intrínseco",
    "top100.export_button": "Descargar (Excel)",
    "top100.tab_quality_on_sale": "Calidad en oferta",
    "top100.quality_on_sale_show_all_button": "Mostrar todo ({count})",
    "top100.tab_market": "Top 20 · {country}",
    "top100.country_canada": "Canadá",
    "top100.country_united_kingdom": "Reino Unido",
    "top100.country_japan": "Japón",
    "top100.country_europe": "Europa",
    "top100.country_france": "Francia",
    "top100.country_germany": "Alemania",
    "top100.country_netherlands": "Países Bajos",
    "top100.country_switzerland": "Suiza",
    "top100.country_sweden": "Suecia",
    # TASK 93 (Director-directed, 4 Dec 2026) - see the EN block's own
    # comment for this key.
    "top100.country_norway": "Noruega",
    "top100.demonym_canada": "canadienses",
    "top100.demonym_united_kingdom": "británicas",
    "top100.demonym_japan": "japonesas",
    "top100.demonym_europe": "europeas",
    "top100.market_count_line": "{count} empresas {demonym} están en el Top 200 de esta semana.",
    "top100.market_count_line_generic": "{count} empresas de {country} están en el Top 200 de esta semana.",
    "top100.empty_tab": "Aún no hay nada que mostrar aquí.",
    "top100.col_value_score": "Value Score",
    "top100.col_mos": "MOS",
    "top100.col_research_score": "Puntuación de Investigación",
    "top100.col_your_score": "Puntuación de esta empresa",
    "top100.div_prefix": "Div",
    "top100.no_div": "sin div",
    "top100.dividend_yield_label": "Rentabilidad por dividendo",
    "top100.market_structure_label": "Estructura del mercado",
    "top100.easy_decision_label": "¿Decisión fácil?",
    "top100.structure_monopoly": "MONOPOLIO",
    "top100.structure_duopoly": "DUOPOLIO",
    "top100.structure_oligopoly": "OLIGOPOLIO",
    "top100.structure_competitive": "COMPETITIVO",
    "top100.one_foot_yes_chip": "✓ VALLA BAJA",
    "top100.one_foot_no_chip": "✗ LISTÓN ALTO",
    "top100.business_quality_label": "Calidad del negocio:",
    "top100.big_wave_label": "Ola que surfear:",
    "top100.munger_yes_chip": "◆ CALIDAD MUNGER",
    "top100.munger_no_chip": "◇ SIN CALIDAD MUNGER",
    "top100.big_wave_tailwind_chip": "🌊 GRAN OLA",
    "top100.big_wave_flat_chip": "〰 AGUAS CALMAS",
    "top100.big_wave_headwind_chip": "⛔ CONTRA LA MAREA",
    "top100.methodology_munger_wave": (
        "**Calidad del negocio frente a gran ola.** Dos veredictos "
        "descriptivos más, ambos solo informativos y sin efecto alguno "
        "en la clasificación. El veredicto de calidad del negocio (con "
        "o sin calidad Munger) se juzga sobre el NEGOCIO en sí, nunca "
        "sobre el precio actual. El veredicto de la gran ola (a favor, "
        "aguas calmas o en contra) se juzga sobre el MERCADO de la "
        "empresa, nunca sobre su propia ejecución ni su cuota en él."
    ),
    "top100.filter_heading": "Filtro",
    "top100.filter_munger_label": "Calidad del negocio (Munger)",
    "top100.filter_wave_label": "Gran ola",
    "top100.filter_option_all": "Todo",
    "top100.filter_option_yes": "Sí",
    "top100.filter_option_no": "No",
    "top100.filter_option_tailwind": "Viento a favor",
    "top100.filter_option_flat": "Aguas calmas",
    "top100.filter_option_headwind": "Viento en contra",
    "top100.filter_result_all": "Mostrando **{n} de {total}** empresas",
    "top100.filter_result_active": (
        "Mostrando **{n} de {total}** empresas · se mantienen los puestos de la lista completa"
    ),
    "top100.filter_no_matches": "Ninguna empresa coincide con estos filtros.",
    "top100.filter_clear_button": "Limpiar filtros",
    "top100.methodology_filters": (
        "**Filtros.** La fila de filtros usa los mismos veredictos ya "
        "mostrados en cada tarjeta - solo oculta o muestra filas que "
        "ya están en la página, nunca cambia un puesto ni una "
        "puntuación."
    ),
    "top100.methodology_dcf_unreliable": (
        "**Exclusión por DCF no confiable.** Una empresa cuyo valor del "
        "modelo resulta más de 3 veces su precio actual se trata como "
        "un artefacto de datos, no como un descuento real, y queda "
        "excluida por completo del grupo del Top 200 - nunca consume "
        "una llamada de puntuación ni ocupa un puesto que otra empresa "
        "podría haber llenado."
    ),
    "top100.dcf_unreliable_chip": "DCF no confiable",
    "top100.dcf_unreliable_tooltip": (
        "Valor del modelo superior a 3× el precio — se trata como un "
        "artefacto de datos, no un descuento."
    ),
    "top100.quality_exception_chip": "Admitida: alta calidad + foso (valoración > 3x precio)",
    "top100.support_chip": "Soporte {month_year} · {price} · +{pct_above}% por encima",
    "top100.support_chip_5y_low": "Soporte {month_year} · {price} · {flag} · +{pct_above}% por encima",
    "top100.support_5y_low_flag": "mínimo 5a+",
    "top100.no_support_chip": "Sin soporte por debajo - mínimo desde {month_year}",
    "top100.support_drop_suffix": " · {drop}% desde el máximo de 12 meses",
    # TASK 39 (Director-directed): "−52% desde el máximo de ago 2023 (máximo de 3 años)".
    "top100.drop_chip": "{drop}% desde el máximo de {month_year} (máximo de 3 años)",
    "top100.drop_tooltip": (
        "Cierre semanal más alto en los últimos 3 años.\n"
        "Máximo {peak_price} ({peak_date}) · actual {price} · {drop}% por debajo de ese máximo"
    ),
    # TASK 44 item 10 (Director-directed, 11 Nov 2026): chips de lista cruzada.
    "top100.cross_list_also_on_sale_chip": "★ También en Calidad en oferta · #{rank}",
    "top100.cross_list_also_in_top200_chip": "★ También en el Top 200 · #{rank} en general",
    "top100.support_tooltip": (
        "Mínimo pivote semanal (3,3), no roto (regla de 2 cierres) - la "
        "misma lógica que tus niveles de TradingView.\n"
        "Precio {price} · soporte {support} (semana del {support_date}) "
        "· próximo soporte por debajo: {next_support}\n"
        "Consulta tu gráfico para la autoridad."
    ),
    "top100.no_support_tooltip": (
        "Mínimo pivote semanal (3,3), no roto (regla de 2 cierres) - la "
        "misma lógica que tus niveles de TradingView.\n"
        "Precio {price} · ningún mínimo pivote confirmado sobrevive por "
        "debajo - mínimo cierre semanal desde {lowest_since_date}: "
        "{lowest_since}\n"
        "Consulta tu gráfico para la autoridad."
    ),
    "mos.model_unreliable": "Modelo no confiable",
    "top100.previous_rubric_chip": "rúbrica anterior",
    "top100.stale_valuation_chip": "valoración de hace {n} días",
    "top100.changes_strip_rule_changed": "cambió la regla de selección — la comparación se reanuda mañana",
    "top100.shelf_heading": "Esperando puntuación / no evaluadas",
    "top100.shelf_chip_awaiting": "⏳ EN ESPERA",
    "top100.shelf_caption_awaiting": "se puntúa en cuanto lleva {n} noches consecutivas con un puesto en el pool",
    "top100.shelf_caption_awaiting_newcomer": "se puntúa tras {total} noches en el pool (noche {n} de {total})",
    "top100.shelf_caption_awaiting_queued": "en cola para la puntuación de esta noche",
    "top100.shelf_caption_awaiting_delayed": "puntuación retrasada - la última ejecución falló ({date})",
    "top100.shelf_caption_scoring_failed": "la puntuación falló — se reintentará tras el próximo cambio de rúbrica",
    "top100.shelf_chip_not_rated": "◇ NO EVALUADA",
    "top100.shelf_caption_not_rated": "No hay suficiente información pública para una puntuación analítica.",
    # COMMIT 3 of instruction_top200_unrated_and_blank_replies_combined.md
    # (5 Oct 2026) - same strings as the EN block above, following this
    # file's own existing convention.
    "top100.not_rated_section_heading": "No evaluadas",
    "top100.not_rated_section_caption": (
        "Estas empresas puntuaron lo suficiente en los números como para ser consideradas "
        "para el Top 200, pero no tienen una calificación. No forman parte de la "
        "clasificación anterior."
    ),
    "top100.not_rated_group_model_heading": "Información insuficiente para calificar",
    "top100.not_rated_group_model_caption": (
        "El modelo determinó que no conocía la empresa lo bastante bien como para calificarla."
    ),
    "top100.not_rated_group_failed_heading": "No se pudo calificar",
    "top100.not_rated_group_failed_caption": (
        "Se intentó la calificación y falló. Se volverá a intentar más adelante."
    ),
    "top100.origin_pool_badge": "🌐 TOP 200 · #{rank}",
    "top100.origin_pool_tooltip": "En el Top 200 global por Value Score — puesto global #{rank}.",
    "top100.origin_extension_badge": "＋ EXTENSIÓN ASX",
    "top100.origin_extension_tooltip": (
        "Fuera del Top 200 global — agregada desde los escaneos ASX para que "
        "Australia siempre presente veinte completas; puntuada de forma "
        "idéntica."
    ),
    "top100.also_trades_as_chip": "también cotiza como {ticker}",
    "top100.recent_added_chip": "Añadido recientemente · {date}",
    "top100.why_here_label": "detalle completo por dimensión",
    "top100.tradability_chip": "⚠ spread amplio · {pct}% - costoso de operar",
    "top100.sentiment_fearful": "Temeroso",
    "top100.sentiment_neutral": "Neutral",
    "top100.sentiment_greedy": "Codicioso",
    "top100.inversion_line": "⚠ Inversión: {scenario} — severidad {severity}/5",
    "top100.refresh_all_button": "🔄 Actualizar todo (propietario)",
    "top100.refresh_all_running": "Enviando una nueva ejecución de puntuación por API por lotes para cada empresa del conjunto...",
    "top100.refresh_all_submitted": (
        "Actualización enviada - el lote {batch_id} está evaluando ahora "
        "cada empresa del conjunto bajo la rúbrica actual."
    ),
    "top100.refresh_all_nothing": "Nada que actualizar - el conjunto está vacío (aún no hay datos de escaneo).",
    "top100.dim_ai_exposure": "Exposición a la IA",
    "top100.dim_competitive_position": "Posición competitiva",
    "top100.dim_regulatory_legal": "Regulatorio y legal",
    "top100.dim_customer_concentration": "Concentración de clientes",
    "top100.dim_pricing_power": "Poder de fijación de precios y traspaso de costos",
    "top100.dim_accounting_quality": "Calidad contable",
    "top100.dim_balance_sheet_fixed_charges": "Balance y cargos fijos",
    "top100.dim_management": "Calidad de la gestión",
    "top100.dim_capital_allocation": "Asignación de capital",
    "top100.dim_reinvestment_runway": "Margen de reinversión",
    "top100.dim_anchor_ai_exposure": "5 = inmune o beneficiaria de la IA; 1 = directamente sustituible por una herramienta de IA",
    "top100.dim_anchor_competitive_position": "5 = estructuralmente más rentable que competidores nombrados por una razón duradera; 1 = indiferenciada entre rivales más fuertes",
    "top100.dim_anchor_regulatory_legal": "5 = la regulación obliga a comprar el producto; 1 = riesgo político/de contratación existencial o litigio importante",
    "top100.dim_anchor_customer_concentration": "5 = miles de clientes pequeños; 1 = un cliente representa más del ~30% de los ingresos",
    "top100.dim_anchor_pricing_power": "5 = sube precios repetidamente por encima de la inflación sin perder volumen; 1 = una pura tomadora de precios",
    "top100.dim_anchor_accounting_quality": "5 = conversión de caja del 80-120% del beneficio neto con capitalización mínima de costos; 1 = capitalización agresiva infla materialmente el FCF reportado",
    "top100.dim_anchor_balance_sheet_fixed_charges": "5 = caja neta con una estructura de costos flexible; 1 = apalancada con un muro de deuda cercano o costos fijos elevados",
    "top100.dim_anchor_management": "5 = un largo historial de cumplir lo prometido; 1 = un problema de credibilidad (dejar en blanco libremente si no se conoce públicamente)",
    "top100.dim_anchor_capital_allocation": "5 = un historial disciplinado y acretivo de ROIC incremental; 1 = deterioros repetidos que destruyen valor",
    "top100.dim_anchor_reinvestment_runway": "5 = un largo margen para redesplegar capital a los retornos actuales altos; 1 = dominante sin dónde poner el dinero",

    # -----------------------------------------------------------------
    # Currency Risk page - ES DRAFT, not professionally reviewed (same
    # convention as every other ES batch in this file).
    # -----------------------------------------------------------------
    "currency_risk.page_title": "\U0001F4B1 Riesgo cambiario",
    "currency_risk.subtitle": "Cuánto puede mover tu moneda - no tus acciones - una posición sin cobertura.",
    "currency_risk.disclaimer": (
        "Datos descritos, calculados en el momento a partir del historial cambiario "
        "guardado en caché diariamente - no es asesoramiento ni una predicción. La "
        "reversión a la media es una tendencia, no una promesa."
    ),
    "currency_risk.base_label": "Desde",
    "currency_risk.quote_label": "Hasta",
    "currency_risk.range_label": "Rango:",
    "currency_risk.range_5y": "5a",
    "currency_risk.range_10y": "10a",
    "currency_risk.range_20y": "20a",
    "currency_risk.range_max": "Máx.",
    "currency_risk.hero_caption": "{quote} por {base} · hoy",
    "currency_risk.same_currency_warning": "Elige dos monedas distintas para comparar.",
    "currency_risk.no_data": "No hay historial cambiario disponible para {base}/{quote} en este momento.",
    "currency_risk.stale_warning": (
        "Mostrando el último historial guardado en caché con éxito - la actualización de "
        "hoy no llegó, así que esto puede tener un día o más de antigüedad."
    ),
    "currency_risk.band_label": "banda ±1σ",
    "currency_risk.avg_line_label": "promedio del período {average}",
    "currency_risk.section_a_heading": "A — Dónde se ubica el tipo de cambio en su propio historial",
    "currency_risk.section_a_why": (
        "La línea punteada es el promedio del período; la banda sombreada es ±1 desviación "
        "estándar del tipo de cambio diario a su alrededor - una lectura simple de si el "
        "tipo de cambio actual está caro o barato respecto a su propio historial reciente."
    ),
    "currency_risk.section_a_caption": (
        "El percentil es la posición del tipo de cambio actual dentro de los cierres "
        "diarios de esta ventana (percentil 100 = el cierre más alto de la ventana). La "
        "volatilidad anualizada es la medida estándar día a día (desviación estándar de "
        "los retornos logarítmicos diarios × √252) - un número distinto de la banda ±1σ "
        "del nivel de arriba."
    ),
    "currency_risk.tile_today": "Hoy",
    "currency_risk.tile_average": "Promedio del período",
    "currency_risk.tile_vs_average": "vs promedio",
    "currency_risk.tile_range": "Rango del período",
    "currency_risk.tile_percentile": "Percentil",
    "currency_risk.tile_vol": "Vol. anualizada",
    "currency_risk.percentile_value_en": "{n}{suffix}",
    "currency_risk.percentile_value_es": "{n}",
    "currency_risk.section_b_heading": "B — Riesgo del período de tenencia: lo que ha hecho el FX en un año, históricamente",
    "currency_risk.section_b_why": (
        "Cada cambio en ventanas móviles de 12 meses en este rango, agrupado. Rojo = la "
        "moneda base se fortaleció durante ese año (un lastre para una tenencia extranjera); "
        "verde = se debilitó (un viento a favor). Las barras llevan su propio conteo, nunca "
        "solo el color."
    ),
    "currency_risk.section_b_caption": (
        "La pregunta honesta de dimensionamiento: en un solo año, la moneda por sí sola ha "
        "movido históricamente una tenencia extranjera sin cobertura en la cifra de \"peor "
        "12 meses\" de abajo - a menudo más de lo que vale una ventaja de selección de "
        "acciones."
    ),
    "currency_risk.bucket_y_axis": "proporción de ventanas móviles de 12 meses",
    "currency_risk.bucket_lt_m10": "< −10%",
    "currency_risk.bucket_m10_m5": "−10 a −5%",
    "currency_risk.bucket_m5_0": "−5 a 0%",
    "currency_risk.bucket_0_p5": "0 a +5%",
    "currency_risk.bucket_p5_p10": "+5 a +10%",
    "currency_risk.bucket_gt_p10": "> +10%",
    "currency_risk.tile_worst": "Peor movimiento 12m",
    "currency_risk.tile_best": "Mejor movimiento 12m",
    "currency_risk.tile_swing": "Variación típica 12m (±1σ)",
    "currency_risk.not_enough_data_for_distribution": (
        "Aún no hay suficiente historial en este rango para calcular una distribución "
        "móvil de 12 meses - prueba con un rango más largo."
    ),
    "currency_risk.section_c_heading": "C — Qué significa para TU posición",
    "currency_risk.section_c_why": (
        "Ingresa un tamaño de posición y los tres escenarios de abajo cotizan solo el "
        "tramo cambiario - antes de cualquier movimiento del activo subyacente."
    ),
    "currency_risk.section_c_caption": (
        "Cálculos descritos, no asesoramiento - el complemento de dimensionamiento de "
        "posición de la propia leyenda de exposición cambiaria del Top 200."
    ),

    # SECTION B, COMMIT B3 of instruction_top200_amendments_and_
    # currency_view.md (5 Oct 2026): the extra "margin of safety in
    # your currency" table.
    "currency_risk.mos_view_heading": "Margen de seguridad, vista en {base} ({ticker})",
    "currency_risk.mos_view_starting_figure": (
        "Punto de partida: el margen de seguridad de {ticker} en su moneda de cotización "
        "({currency}) es {mos}."
    ),
    "currency_risk.mos_view_col_scenario": "Escenario",
    "currency_risk.mos_view_col_effect": "Efecto de la moneda",
    "currency_risk.mos_view_col_margin": "Margen de seguridad resultante",
    "currency_risk.mos_view_col_adjusted_value": "Valor ajustado por moneda",
    "currency_risk.mos_view_adjusted_value_explainer": (
        "Lo que vale la estimación para un inversor en {home} a ese tipo "
        "de cambio, en {stock} de hoy."
    ),
    "currency_risk.mos_view_caption": (
        "El margen de seguridad de {ticker}, descrito en términos de {stock} convertido "
        "mediante cada escenario anterior - un cálculo descrito, no una predicción."
    ),
    "currency_risk.mos_view_close_button": "Cerrar",
    "currency_risk.mos_view_unavailable_no_valuation": (
        "No pudimos confirmar una valoración para {ticker} en este momento, por lo que la "
        "vista de moneda no está disponible."
    ),
    "currency_risk.mos_view_unavailable_no_currency": (
        "No pudimos confirmar la moneda de cotización de {ticker} en este momento, por lo que "
        "la vista en tu moneda no está disponible."
    ),
    "currency_risk.mos_view_unavailable_same_currency": "{ticker} cotiza en tu moneda local.",
    "currency_risk.mos_view_unavailable_currency_mismatch": (
        "{ticker} cotiza en {currency} - cambia \"A\" a {currency} para ver su vista en esa moneda."
    ),
    "currency_risk.mos_view_unavailable_no_pair": (
        "La vista en moneda de {ticker} no está disponible para {base}/{quote} en este momento."
    ),
    "currency_risk.position_label": "Tamaño de la posición ({base})",
    "currency_risk.scenario_average_label": "Si {base} revierte al promedio del período ({rate})",
    "currency_risk.scenario_plus_1sigma_label": "Si {base} alcanza +1σ ({rate})",
    "currency_risk.scenario_minus_1sigma_label": "Si {base} cae a −1σ ({rate})",

    # A6 - PREPARED, NOT YET WIRED INTO ANY LIVE PAGE (see the EN dict's
    # own comment above these same two keys).
    "a6_future.beta_label": "Beta",
    "a6_future.beta_not_used_note": "Se muestra solo a título informativo - no se usa en esta valoración.",

    "portfolio.health_explainer.v2_heading": "Método de noticias v2 (vigente ahora)",
    "portfolio.health_explainer.v2_body": (
        "El componente Thesis es solo el promedio de los fundamentos (sin "
        "mezcla de noticias) - se limita a 30 únicamente mientras exista "
        "un evento que rompe la tesis todavía vigente (que no haya "
        "decaído por completo).\n"
        "\n"
        "El peso de las noticias decae en línea recta hasta llegar "
        "exactamente a 0: a los 90 días para noticias materiales, "
        "temporales o positivas; a los 180 días para noticias que rompen "
        "la tesis (el método anterior nunca bajaba de 0.5).\n"
        "\n"
        "El mismo evento reportado por varios medios, incluso en varios "
        "días distintos, cuenta una sola vez - se agrupa dentro de los 7 "
        "días desde su primer reporte, nunca una vez por día.\n"
        "\n"
        "Ajuste del puntaje general de salud: limitado a 15 puntos, "
        "salvo que exista un evento que rompe la tesis todavía vigente, "
        "en cuyo caso el límite es 55 (el mismo tope que alcanzaba el "
        "método anterior)."
    ),

    "portfolio.at_purchase.heading": "Al momento de la compra",
    "portfolio.at_purchase.date": "Fecha base",
    "portfolio.at_purchase.price": "Precio al comprar",
    "portfolio.at_purchase.intrinsic_value": "Valor intrínseco al comprar",
    "portfolio.at_purchase.mos": "Margen de seguridad al comprar",
    "portfolio.at_purchase.iv_model_note": (
        "Calculado con el modelo de valoración tal como era en la fecha "
        "de compra (el diseño de la tasa de descuento, las reglas de "
        "crecimiento y los ajustes de la tasa libre de riesgo cambian con "
        "el tiempo) - no es directamente comparable con el modelo actual."
    ),
    "portfolio.at_purchase.quality_score": "Puntaje de calidad al comprar",
    "portfolio.at_purchase.revenue_growth": "Crecimiento de ingresos al comprar",
    "portfolio.at_purchase.earnings_growth": "Crecimiento de ganancias al comprar",
    "portfolio.at_purchase.profit_margin": "Margen de beneficio al comprar",
    "portfolio.at_purchase.roe": "ROE al comprar",
    "portfolio.at_purchase.debt_to_equity": "Deuda/patrimonio al comprar",
    "portfolio.at_purchase.fcf_growth": "Crecimiento de FCF al comprar",
    "portfolio.at_purchase.dividend_rate": "Tasa de dividendo al comprar",
    "portfolio.at_purchase.value_score_estimate": "Value Score al comprar (estimado)",
    "portfolio.at_purchase.value_score_note": (
        "Solo un rango estimado - la psicología no se guardó al momento "
        "de la compra, así que se usan los límites propios de la fórmula "
        "(-50/+50) como cota baja/alta, con el descubrimiento tratado "
        "como no medido. El corte actual de las 200 es {cutoff} como "
        "referencia."
    ),
    "portfolio.at_purchase.cutoff_unavailable": "n/d (todavía no hay un pool seleccionado)",

    # TASK 105 (Commodities, 18 Dec 2026).
    "nav.commodities": "Materias primas",
    "commodities.title": "Materias primas",
    "commodities.subtitle": (
        "Dónde se encuentra cada materia prima en su ciclo, qué está "
        "impulsando el precio, y a qué empresas de este sitio ayuda o "
        "perjudica. Los precios se actualizan cada noche, el comentario "
        "cada semana."
    ),
    "commodities.what_changed_title": "Qué cambió esta semana",
    "commodities.what_changed_empty": "Sin cambios de etiqueta esta semana.",
    "commodities.one_month_move_title": "Movimiento a 1 mes",
    "commodities.group.all": "Todas",
    "commodities.group.precious": "Metales preciosos",
    "commodities.group.industrial_metals": "Metales industriales",
    "commodities.group.energy": "Energía",
    "commodities.group.battery_nuclear": "Baterías y nuclear",
    "commodities.group.grains": "Granos",
    "commodities.group.softs": "Blandos",
    "commodities.group.livestock_dairy": "Ganado y lácteos",
    "commodities.range.1y": "1A", "commodities.range.5y": "5A", "commodities.range.10y": "10A",
    "commodities.label.tailwind": "Viento a favor", "commodities.label.neutral": "Neutral",
    "commodities.label.headwind": "Viento en contra",
    "commodities.exposed_label": "Expuestas:",
    "commodities.full_view_link": "Vista completa",
    "commodities.back_to_all": "Volver a todas las materias primas",
    "commodities.price_not_available": "Precio no disponible",
    "commodities.price_not_available_stale": "Precio no disponible (último precio {date})",
    "commodities.proxy_label": "Proxy: {name}",
    "commodities.one_month": "1 mes", "commodities.one_year": "1 año",
    "commodities.ten_year_range": "Rango de 10 años",
    "commodities.ten_year_low": "Mínimo de 10 años", "commodities.ten_year_high": "Máximo de 10 años",
    "commodities.today": "Hoy",
    "commodities.price_and_producers_title": "Precio y productoras, indexado a 100",
    "commodities.chart_legend_commodity": "{name}",
    "commodities.chart_legend_producers": "Productoras de {name} en este sitio",
    "commodities.view_in_short_title": "La visión en breve",
    "commodities.tailwinds_title": "Vientos a favor",
    "commodities.headwinds_title": "Vientos en contra",
    "commodities.who_helps_title": "A quién ayuda un precio más alto",
    "commodities.who_hurts_title": "A quién perjudica un precio más alto",
    "commodities.no_exposure_in_universe": "Ninguna empresa de los universos propios de este sitio tiene una exposición directa y confiable.",
    "commodities.exposure_level.high": "Alto",
    "commodities.exposure_level.medium": "Medio",
    "commodities.exposure_level.low": "Bajo",
    "commodities.exposure_show_all_button": "Mostrar todo ({count})",
    "commodities.what_would_change_title": "Qué cambiaría esta visión",
    "commodities.past_calls_title": "Llamadas anteriores",
    "commodities.past_calls_note": (
        "Cada cambio tiene fecha y se conserva, con el precio de ese día, "
        "para que los lectores puedan comprobar cómo resultaron las llamadas."
    ),
    "commodities.past_calls_empty": "Todavía no hay cambios de etiqueta registrados.",
    "commodities.footer_note": (
        "Viento a favor y viento en contra describen la presión sobre el "
        "precio de la materia prima, no sobre ninguna empresa en particular. "
        "Un precio del petróleo más alto ayuda a las productoras y perjudica "
        "a las aerolíneas. El comentario lo escribe la IA a partir de fuentes "
        "fechadas y no es asesoramiento financiero."
    ),
    "commodities.strength.strong": "Fuerte", "commodities.strength.medium": "Medio",
    "commodities.strength.weak": "Débil",
    "commodities.driver_type.recent": "Reciente", "commodities.driver_type.long_term": "A largo plazo",
    "commodities.driver_mark.new": "Nuevo", "commodities.driver_mark.stronger": "Más fuerte",
    "commodities.driver_mark.weaker": "Más débil", "commodities.driver_mark.unchanged": "Sin cambios",
    "commodities.source_and_date": "Fuente y fecha indicadas aquí",
    "commodities.unavailable_title": "No disponible por ahora",
    "commodities.ai_off_note": "El comentario todavía no es público.",

    # TASK 107 (Industries, 19 Dec 2026).
    "nav.industries": "Industrias",
    "nav.more_industries_desc": "Alcista o bajista por industria, en cada mercado principal, con sus impulsores.",
    "industries.title": "Industrias",
    "industries.subtitle": (
        "Si cada industria está en una fase alcista o bajista, cuánto tiempo "
        "lleva y qué la está impulsando - en EE. UU., Australia, el Reino "
        "Unido, Europa, Canadá y empresas extranjeras que cotizan en EE. UU."
    ),
    "industries.universe_filter_label": "Mercado",
    "industries.group_filter_label": "Grupo",
    "industries.group.all": "Todos",
    "industries.search_label": "Buscar industrias",
    "industries.search_placeholder": "Buscar por nombre de industria",
    "industries.what_changed_title": "Qué cambió",
    "industries.what_changed_empty": "Sin cambios de etiqueta en las últimas 2 semanas.",
    "industries.event.start": "fase iniciada", "industries.event.end": "fase terminada",
    "industries.phase.long_bull": "Alcista largo", "industries.phase.short_bull": "Alcista corto",
    "industries.phase.neutral": "Neutral", "industries.phase.short_bear": "Bajista corto",
    "industries.phase.long_bear": "Bajista largo", "industries.phase.no_label": "Sin etiqueta",
    "industries.label.long_bull": "Alcista largo", "industries.label.short_bull": "Alcista corto",
    "industries.label.neutral": "Neutral", "industries.label.short_bear": "Bajista corto",
    "industries.label.long_bear": "Bajista largo",
    "industries.reason.too_few_companies": "Muy pocas empresas",
    "industries.reason.not_enough_history": "Historial insuficiente",
    "industries.since_date": "Desde {date}", "industries.since_at_least": "Al menos {months} meses",
    "industries.change_since_began": "Cambio desde que empezó:",
    "industries.pct_uptrend": "Empresas en tendencia alcista:",
    "industries.tailwind": "Viento a favor", "industries.headwind": "Viento en contra",
    "industries.updated": "Actualizado",
    "industries.full_view_link": "Vista completa",
    "industries.back_to_all": "Volver a todas las industrias",
    "industries.no_label_section_title": "Sin etiqueta todavía ({n})",
    "industries.footer_note": (
        "Las etiquetas se fijan solo por reglas de precio, nunca por IA. "
        "Viento a favor y en contra describen la presión sobre la industria "
        "en conjunto, no sobre una sola empresa. El comentario, cuando se "
        "muestra, lo escribe la IA a partir de fuentes fechadas y no es "
        "asesoramiento financiero."
    ),
    "industries.all_universes_title": "Cada industria, cada mercado",
    "industries.view_in_short_title": "La vista en breve",
    "industries.tailwinds_title": "Vientos a favor", "industries.headwinds_title": "Vientos en contra",
    "industries.strength.strong": "Fuerte", "industries.strength.medium": "Media",
    "industries.strength.weak": "Débil",
    "industries.driver_type.recent": "Reciente", "industries.driver_type.long_term": "A largo plazo",
    "industries.source_and_date": "Fuente y fecha indicadas aquí",
    "industries.cycle_or_lasting_title": "Ciclo o cambio duradero",
    "industries.cycle.cycle": "Ciclo", "industries.cycle.lasting": "Cambio duradero", "industries.cycle.both": "Ambos",
    "industries.what_could_end_title": "Qué podría terminar esto",
    "industries.companies_title": "Empresas",
    "industries.no_companies": "Ninguna empresa clasificada aquí por ahora.",
    "industries.quality_in_bear_title": "Empresas de calidad en esta fase bajista",
    "industries.fund_agrees": "El fondo de EE. UU. ({fund}) coincide.",
    "industries.fund_disagrees": "El fondo de EE. UU. ({fund}) muestra {label}.",
    "industries.label_changed_since_explanation": (
        "La etiqueta cambió el {date}. Explicación pendiente en la próxima actualización."
    ),
    "industries.chart_legend_line": "Línea de la industria",
    "industries.chart_legend_average": "Media de 40 semanas",
    "industries.disclaimer": (
        "Las etiquetas y los impulsores de la industria se calculan con los "
        "propios datos del sitio y, cuando se muestra, con comentario de IA "
        "a partir de fuentes públicas fechadas. Esto no es asesoramiento "
        "financiero ni una recomendación de compra o venta de ningún valor."
    ),

    # TASK 108B (Temporary setback, Director-directed).
    "nav.temporary_setback": "Contratiempo temporal",
    "nav.more_temporary_setback_desc": (
        "Empresas cuyo precio cayó fuerte pero parecen pasar por un "
        "contratiempo temporal, no un deterioro permanente."
    ),
    "temp_setback.title": "Contratiempo temporal",
    "temp_setback.subtitle": (
        "Empresas que aparecen en la página Top 200 cuyo precio cayó fuerte, "
        "que aún pasan seis controles fijos de solidez del negocio, y que la "
        "IA juzga como un contratiempo temporal - no duradero - a partir de "
        "titulares fechados únicamente."
    ),
    "temp_setback.filter_source_tab_label": "Pestaña de origen",
    "temp_setback.filter_universe_label": "Mercado",
    "temp_setback.filter_cause_type_label": "Causa",
    "temp_setback.filter_all": "Todos",
    "temp_setback.source_tab.top_200": "Top 200",
    "temp_setback.source_tab.quality_on_sale": "Calidad en oferta",
    "temp_setback.source_tab.near_cutoff": "Cerca del límite",
    "temp_setback.source_tab.rising_stars": "Estrellas en ascenso",
    "temp_setback.source_tab.not_rated": "Sin calificar",
    "temp_setback.cause.leadership_change": "Cambio de liderazgo",
    "temp_setback.cause.acquisition": "Adquisición",
    "temp_setback.cause.legal_regulatory": "Legal o regulatorio",
    "temp_setback.cause.one_off_cost": "Costo único",
    "temp_setback.cause.market_fear": "Temor del mercado",
    "temp_setback.cause.cyclical_dip": "Caída cíclica",
    "temp_setback.empty": "No se encontraron contratiempos temporales hoy.",
    "temp_setback.box_prefix": "Contratiempo temporal",
    "temp_setback.box_none": "Ninguno identificado",
    # TASK 121A2 (Director-directed, urgent, 27 Dec 2026).
    "estimate_revision.forecast_line": "Previsiones: BPA el próximo año",
    "estimate_revision.direction.up": "al alza",
    "estimate_revision.direction.down": "a la baja",
    "estimate_revision.direction.flat": "estable",
    "estimate_revision_filter_label": "Estimaciones",
    # TASK 126 Director fix (30 Dec 2026): see the EN dict's own
    # identical comment above these same 4 keys.
    "top100.estimate_revision_filter_label": "Estimaciones",
    "top100.estimate_revision.direction.up": "Al alza",
    "top100.estimate_revision.direction.down": "A la baja",
    "top100.estimate_revision.direction.flat": "Estable",
    "temp_setback.appears_on_label": "Aparece en",
    "temp_setback.price_fall_label": "Caída de precio desde el máximo de 3 años",
    "temp_setback.checks_passed_label": "Controles aprobados",
    "temp_setback.cause_label": "Causa",
    "temp_setback.why_temporary_label": "Por qué parece temporal",
    "temp_setback.what_would_make_permanent_label": "Qué lo haría permanente",
    "temp_setback.mos_label": "MOS", "temp_setback.quality_label": "Calidad",
    "temp_setback.deep_dive_link_label": "Análisis a fondo",
    "temp_setback.sort_price_fall_desc": "Mayor caída de precio primero",
    "temp_setback.ai_pending": "Evaluación de causa pendiente.",
    "temp_setback.disclaimer": (
        "Los seis controles se calculan con reglas fijas; la causa, y si "
        "parece temporal, es comentario de IA a partir de titulares públicos "
        "fechados únicamente. Esto no es asesoramiento financiero ni una "
        "recomendación de compra o venta de ningún valor."
    ),
    "temp_setback.v2.colour.green": "Gran oportunidad",
    "temp_setback.v2.colour.light_green": "Oportunidad",
    "temp_setback.v2.colour.amber": "Vigilar",
    "temp_setback.v2.colour.red": "Probablemente duradero",
    "temp_setback.v2.verdict.temporary": "temporal",
    "temp_setback.v2.verdict.lasting": "duradero",
    "temp_setback.v2.verdict.unclear": "incierto",
    "temp_setback.v2.confidence.high": "alta",
    "temp_setback.v2.confidence.medium": "media",
    "temp_setback.v2.confidence.low": "baja",
    "temp_setback.v2.verdict_label": "Veredicto",
    "temp_setback.v2.watch_label": "Vigilar",
    "temp_setback.v2.open_full_analysis": "Ver análisis completo",
    "temp_setback.v2.trigger_label": "Detonante",
    "temp_setback.v2.scope_label": "Específico de la empresa o más amplio",
    "temp_setback.v2.damage_label": "Daño vs caída",
    "temp_setback.v2.can_absorb_label": "¿Puede la empresa absorberlo?",
    "temp_setback.v2.earning_power_label": "Capacidad de ganancias a largo plazo",
    "temp_setback.v2.precedent_label": "Precedente",
    "temp_setback.v2.market_vs_evidence_label": "Visión del mercado vs evidencia",
    "temp_setback.v2.recovery_signals_label": "Qué señalaría la recuperación",
    "temp_setback.v2.permanent_if_label": "Se volvería permanente si",
    "temp_setback.v2.sources_label": "Fuentes",
    "temp_setback.v2.also_in_top200": "También en el Top 200",
    "temp_setback.v2.disclaimer": (
        "Un análisis de IA más profundo de este contratiempo, a partir de los mismos seis "
        "controles más titulares públicos fechados - el color de oportunidad se calcula con "
        "reglas fijas a partir de las respuestas de daño/veredicto/confianza de la IA, nunca "
        "elegido por la IA misma. Esto no es asesoramiento financiero ni una recomendación de "
        "compra o venta de ningún valor."
    ),
    # TASK 116 (Director-directed, 26 Dec 2026) - "Cyclical gems".
    "top100.tab_cyclical_gems": "Joyas cíclicas",
    "cyclical_gems.subtitle": (
        "Negocios cíclicos y de materias primas sólidos, cerca del punto más "
        "bajo de su ciclo, con probabilidad de sobrevivirlo y recuperarse con fuerza."
    ),
    "cyclical_gems.empty": "No se encontraron joyas cíclicas hoy.",
    "cyclical_gems.box_prefix": "Empresa cíclica",
    "cyclical_gems.card_line_on_tab": "ver Joyas cíclicas ({colour})",
    "cyclical_gems.card_line_reason": "{reason}",
    "cyclical_gems.colour.green": "Gran oportunidad",
    "cyclical_gems.colour.light_green": "Oportunidad",
    "cyclical_gems.colour.amber": "Vigilar",
    "cyclical_gems.colour.red": "Probablemente estructural",
    "cyclical_gems.colour.pending": "Evaluación pendiente",
    "cyclical_gems.also_in_top200_badge": "\u2b50 También en el Top 200",
    "cyclical_gems.verdict_label": "Veredicto",
    "cyclical_gems.watch_label": "Vigilar",
    "cyclical_gems.what_turns_label": "Qué cambia el ciclo",
    "cyclical_gems.peer_comparison_label": "Frente a pares",
    "cyclical_gems.structural_label": "Qué lo haría estructural",
    "cyclical_gems.ai_pending": "Análisis completo pendiente.",
    "cyclical_gems.disclaimer": (
        "Los seis controles se calculan con reglas fijas; el veredicto (cíclico, "
        "estructural o incierto) y el análisis completo son comentario de IA a "
        "partir de titulares públicos fechados únicamente. Esto no es "
        "asesoramiento financiero ni una recomendación de compra o venta de "
        "ningún valor."
    ),
}


def t(key, lang="en", **fmt):
    """EN-fallback lookup: an ES translation is used only when lang=="es"
    AND that key actually has one; every other case (lang=="en", or an
    ES-incomplete key) returns the EN value unchanged - the mechanism
    that keeps the English site byte-identical while Spanish coverage
    fills in incrementally. Missing from EN entirely -> the key itself,
    so a typo shows up as visible mojibake instead of a silent blank."""
    _s = None
    if lang == "es":
        _s = ES.get(key)
    if _s is None:
        _s = EN.get(key, key)
    return _s.format(**fmt) if fmt else _s


# -----------------------------------------------------------------
# Español completion, Part 2: month-name localization for the "%d %b %Y"
# date stamps the notification emails build (digest_engine.py,
# weekly_brief_engine.py, portfolio_watchdog_engine.py, announce_engine.py
# - the last of these previously carried this exact gap as a documented,
# accepted limitation, see the "email.announce.*" comment above). A small
# manual map rather than Python's own locale machinery, which would need a
# Spanish locale installed on the Railway server - a real deployment
# dependency the instruction's own "no server locale dependency" note
# rules out.
# -----------------------------------------------------------------

_MONTH_ABBREV_ES = {
    "Jan": "ene", "Feb": "feb", "Mar": "mar", "Apr": "abr",
    "May": "may", "Jun": "jun", "Jul": "jul", "Aug": "ago",
    "Sep": "sep", "Oct": "oct", "Nov": "nov", "Dec": "dic",
}


def format_date_dmy(dt, lang="en"):
    """"%d %b %Y" (e.g. "05 Sep 2026") with the month abbreviation
    translated when lang=="es" (e.g. "05 sep 2026") - day and year are
    plain digits, unaffected by language. lang="en" (the default, and any
    other/unknown lang) renders EXACTLY as dt.strftime("%d %b %Y") always
    has, so every existing English caller is byte-identical."""
    day = dt.strftime("%d")
    year = dt.strftime("%Y")
    mon_en = dt.strftime("%b")
    mon = _MONTH_ABBREV_ES.get(mon_en, mon_en) if lang == "es" else mon_en
    return f"{day} {mon} {year}"


def format_date_dm(dt, lang="en"):
    """"%d %b" (e.g. "13 Sep") - day + month, no year, month abbreviation
    translated when lang=="es" (e.g. "13 sep"). Part 49: the Rebalance
    sandbox's saved-mix chips show "saved 13 Sep" with no year (mixes are
    recent, short-lived what-ifs - the mock's own format), so this is a
    dedicated sibling of format_date_dmy rather than a widened signature,
    same "don't touch an existing caller" precedent as format_date_a_d_b
    above. Reuses the same _MONTH_ABBREV_ES map."""
    day = dt.strftime("%d")
    mon_en = dt.strftime("%b")
    mon = _MONTH_ABBREV_ES.get(mon_en, mon_en) if lang == "es" else mon_en
    return f"{day} {mon}"


# Español completion, Part 3: calendar_render.py's day-group labels use
# "%a %d %b" (weekday + month, no year) - a pattern format_date_dmy above
# doesn't cover. Same "small manual map, no server locale dependency"
# approach, kept as a separate map/function rather than widening
# format_date_dmy's own signature, so every existing caller of that
# function (the notification emails) is untouched.
_WEEKDAY_ABBREV_ES = {
    "Mon": "lun", "Tue": "mar", "Wed": "mié", "Thu": "jue",
    "Fri": "vie", "Sat": "sáb", "Sun": "dom",
}


def format_date_a_d_b(dt, lang="en"):
    """"%a %d %b" (e.g. "Mon 05 Sep") with the weekday AND month
    abbreviations translated when lang=="es" (e.g. "lun 05 sep") - the day
    number is a plain digit either way. lang="en" (the default, and any
    other/unknown lang) renders EXACTLY as dt.strftime("%a %d %b") always
    has, so the existing English /calendar page (and the Streamlit results
    calendar, which shares this same helper) stays byte-identical."""
    wd_en = dt.strftime("%a")
    day = dt.strftime("%d")
    mon_en = dt.strftime("%b")
    if lang == "es":
        wd = _WEEKDAY_ABBREV_ES.get(wd_en, wd_en)
        mon = _MONTH_ABBREV_ES.get(mon_en, mon_en)
    else:
        wd, mon = wd_en, mon_en
    return f"{wd} {day} {mon}"


def format_weekday_abbrev(dt, lang="en"):
    """Bare "%a" weekday abbreviation (e.g. "Tue"/"mar"), translated for
    lang=="es" via the same _WEEKDAY_ABBREV_ES map format_date_a_d_b uses.
    Added for the home page's per-row "as of {day}" stale-snapshot note
    (top5_au_us instruction), which needs just the weekday, not the full
    "%a %d %b" day-group label. lang="en" (the default) is exactly
    dt.strftime("%a")."""
    wd_en = dt.strftime("%a")
    return _WEEKDAY_ABBREV_ES.get(wd_en, wd_en) if lang == "es" else wd_en


# -----------------------------------------------------------------
# Standing disclaimers - ES translations only (see module docstring for
# why the EN text isn't duplicated up here). Translated carefully, term
# for term, against the live EN copy at blog_render.DISCLAIMER and
# app.py's _render_footer() - not paraphrased - per the instruction's
# explicit "translate the standing disclaimer carefully" note.
# -----------------------------------------------------------------

DISCLAIMER_ES = (
    "<b>Solo información objetiva y comentario general.</b> "
    "StocksDeepDive publica datos, resultados de modelos y cálculos "
    "descritos a partir de los datos ingresados. Nada en este sitio tiene "
    "en cuenta tus objetivos personales, tu situación financiera o tus "
    "necesidades, y nada aquí constituye asesoramiento sobre productos "
    "financieros ni una recomendación para comprar, mantener o vender "
    "ningún valor. Los resultados de los modelos dependen enteramente "
    "de los datos y supuestos ingresados. Considera buscar el "
    "asesoramiento de un asesor con licencia antes de actuar. Datos "
    "proporcionados por Yahoo Finance, Google Trends, StockTwits y "
    "NewsAPI; las cifras pueden estar retrasadas o ser revisadas."
)

FOOTER_DISCLAIMER_FACTUAL_ES = (
    "<b>Solo información objetiva y resultados de la "
    "calculadora.</b> StocksDeepDive calcula y muestra datos, resultados "
    "de modelos y cálculos descritos a partir de los datos "
    "ingresados. No ofrece asesoramiento sobre productos financieros, "
    "recomendaciones ni opiniones sobre comprar, mantener o vender "
    "ningún valor, y nada en este sitio debe interpretarse como tal. "
    "Los resultados de los modelos dependen enteramente de los datos y "
    "supuestos ingresados, que puedes revisar &mdash; y en algunos casos "
    "modificar &mdash; tú mismo. Los valores mostrados en rojo se "
    "basan en datos predeterminados o estimados. Datos proporcionados por "
    "Yahoo Finance, Google Trends, StockTwits y NewsAPI; las cifras "
    "pueden estar retrasadas o ser revisadas."
)

FOOTER_DISCLAIMER_GENERAL_ES = (
    "<b>Solo información general.</b> StocksDeepDive ofrece "
    "información objetiva y comentario general generado a partir de "
    "datos disponibles públicamente. No tiene en cuenta tus objetivos "
    "personales, tu situación financiera o tus necesidades, y no "
    "constituye asesoramiento financiero. Los puntajes, señales, "
    "zonas de entrada y precios objetivo son resultados de modelos, no "
    "recomendaciones. Considera buscar el asesoramiento de un asesor con "
    "licencia antes de actuar. Datos proporcionados por Yahoo Finance, "
    "Google Trends, StockTwits y NewsAPI; las cifras pueden estar "
    "retrasadas o ser estimadas &mdash; los valores estimados se "
    "muestran en rojo en todo el sitio."
)
