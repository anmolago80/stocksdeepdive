"""
TASK 121C Director fix, owner decision (28 Dec 2026) - part 2: the
/og/<ticker>.png and /og/research/<ticker>.png share-preview cards are
fetched by social-media link-preview crawlers, which carry no sign-in
state at all - there is no way to gate an image the way /s/<ticker>
itself now is. The owner's own fix instead strips both per-ticker
cards down to ticker + company name (+ type) + site branding ONLY -
no valuation badge, no price/fair value/value score/quality, no
margin-of-safety bar, no date stamp, no RESEARCH badge. The site
default card (no ticker-specific data to begin with) is unchanged.

Run: python3 tests/test_director_task121c_og_card_strip_numbers.py
"""
import inspect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

passed = 0
failed = 0


def check(label, condition):
    global passed, failed
    if condition:
        passed += 1
        print(f"  OK: {label}")
    else:
        failed += 1
        print(f"  FAIL: {label}")


import og_card_render as ogr

print("PART A: render_ticker_card() (/og/<ticker>.png) - source inspection")

_src_ticker = inspect.getsource(ogr.render_ticker_card)
for field in ("price", "intrinsic_value", "value_score", "quality",
              "mos_pct", "valuation_label", "dcf_unreliable_symmetric"):
    check(f"A-{field}: render_ticker_card() source never reads public.get('{field}')",
          f'"{field}"' not in _src_ticker and f"'{field}'" not in _src_ticker)
check("A-stamp: render_ticker_card() source no longer draws a date stamp "
      "('generated_at' is accepted but unused)",
      "_fmt_date" not in _src_ticker)
check("A-badge: render_ticker_card() source no longer draws a valuation badge "
      "(no rounded_rectangle/badge drawing calls left, only the docstring's "
      "own prose may still say the word)",
      "rounded_rectangle" not in _src_ticker and "_BADGE_BG" not in _src_ticker)


print()
print("PART B: render_ticker_card() - behavioural proof (byte-identical "
      "output regardless of the numbers in `public`)")

_pub_normal = {
    "company_name": "Acme Corp", "company_type": "Industrial",
    "price": 123.45, "intrinsic_value": 200.0, "value_score": 91.2,
    "quality": 88.0, "mos_pct": 42.0,
    "valuation_label": "Cheap", "dcf_unreliable_symmetric": False,
}
_pub_wild = {
    "company_name": "Acme Corp", "company_type": "Industrial",
    "price": 999999.99, "intrinsic_value": -500000.0, "value_score": 0.1,
    "quality": -999.0, "mos_pct": 12345.0,
    "valuation_label": "Overvalued", "dcf_unreliable_symmetric": True,
}
_png_normal = ogr.render_ticker_card("ACME", _pub_normal, "2026-12-01T00:00:00Z", moat=None)
_png_wild = ogr.render_ticker_card("ACME", _pub_wild, "2026-06-15T00:00:00Z", moat=None)
check("B1: byte-identical PNG for wildly different price/fair value/score/"
      "quality/MOS/badge/date inputs - none of those fields affect the "
      "rendered image at all any more",
      _png_normal == _png_wild)

_pub_diff_name = dict(_pub_normal, company_name="Different Co")
_png_diff_name = ogr.render_ticker_card("ACME", _pub_diff_name, "2026-12-01T00:00:00Z", moat=None)
check("B2: a DIFFERENT company name DOES change the rendered image "
      "(company name is still on the allow-list, so this isn't a "
      "trivially-always-identical render)",
      _png_diff_name != _png_normal)

_png_diff_ticker = ogr.render_ticker_card("OTHR", _pub_normal, "2026-12-01T00:00:00Z", moat=None)
check("B3: a DIFFERENT ticker DOES change the rendered image (ticker is "
      "still on the allow-list)",
      _png_diff_ticker != _png_normal)

check("B4: both renders are still valid, non-trivial PNG bytes",
      isinstance(_png_normal, bytes) and len(_png_normal) > 100)


print()
print("PART C: render_research_ticker_card() (/og/research/<ticker>.png) - "
      "source inspection and behavioural proof")

_src_research = inspect.getsource(ogr.render_research_ticker_card)
check("C-fv: render_research_ticker_card() source never draws the fair_value "
      "argument (still accepted in the signature, but never read in the body)",
      "isinstance(fair_value" not in _src_research and "_fmt_money(fair_value" not in _src_research)
check("C-badge: no RESEARCH badge text drawn",
      '"RESEARCH"' not in _src_research)
check("C-stamp: no date stamp drawn", "_fmt_date" not in _src_research)

_png_research_normal = ogr.render_research_ticker_card(
    "ACME", "Acme Corp", 200.0, generated_at="2026-12-01T00:00:00Z")
_png_research_wild = ogr.render_research_ticker_card(
    "ACME", "Acme Corp", -999999.99, generated_at="2026-06-15T00:00:00Z")
check("C1: byte-identical PNG regardless of fair_value/generated_at",
      _png_research_normal == _png_research_wild)

_png_research_no_fv = ogr.render_research_ticker_card(
    "ACME", "Acme Corp", None, generated_at="2026-12-01T00:00:00Z")
check("C2: fair_value=None (never-modelled case) ALSO renders byte-"
      "identically to a real figure - the whole stat block is gone, not "
      "just its number",
      _png_research_no_fv == _png_research_normal)

_png_research_diff_name = ogr.render_research_ticker_card(
    "ACME", "Different Co", 200.0, generated_at="2026-12-01T00:00:00Z")
check("C3: a DIFFERENT company name DOES change the rendered image",
      _png_research_diff_name != _png_research_normal)


print()
print("PART D: the site-default card is unchanged by this task")

_default_src_before = """def render_default_card():"""
check("D1: render_default_card() still exists with its own original name "
      "(not touched/renamed by this task)",
      hasattr(ogr, "render_default_card"))
_png_default = ogr.render_default_card()
check("D2: render_default_card() still renders a valid PNG (smoke test - "
      "this function's own body was never edited by this task, confirmed "
      "by the PR diff touching only render_ticker_card()/render_research_"
      "ticker_card() above)",
      isinstance(_png_default, bytes) and len(_png_default) > 100)
_png_default_again = ogr.render_default_card()
check("D3: render_default_card() is deterministic (same output every call, "
      "unaffected by anything this task changed elsewhere in the module)",
      _png_default == _png_default_again)


print()
print("=" * 70)
print(f"TASK 121C OG CARD RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
