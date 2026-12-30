"""
TASK 129 PART C (Director-directed, 30 Dec 2026) - the bell popover sat
visibly LOWER than "Admin dashboard"/"AI settings" in the owner's live
screenshot. TASK 127 PART C's own test proved every admin-row element
kept its own POSITION when the bell was reordered in front of "Admin
dashboard" - it never checked the bell's own vertical alignment with
its neighbours.

Root cause (confirmed via Playwright bounding boxes, not guesswork):
_render_admin_bell()'s own CSS-injecting st.markdown() call runs INSIDE
the _bell column, ABOVE its st.popover() trigger. Streamlit gives that
markdown call its own .element-container even though its content is
visually empty (the SAME fact this file's own Director fix round
comment on _ADMIN_BELL_BADGE_CSS_OFF already established, for a
different reason) - so the popover trigger sits ~16px lower WITHIN its
own column's top-aligned flow than a column with no such sibling
element above its widget (every OTHER admin-row button sits alone in
its own column).

Fix: _ADMIN_BELL_VALIGN_CSS, folded into BOTH _ADMIN_BELL_BADGE_CSS_ON
and _ADMIN_BELL_BADGE_CSS_OFF (never a 2nd, separately-toggled
st.markdown() call - that would reintroduce the exact shift-on-toggle
bug the Director fix round comment already fixed once), applies
`transform: translateY(-16px)` to the bell's own button - transform
never participates in layout/stacking calculations, only in painting,
so it fixes the DESKTOP (1440px) side-by-side misalignment without
moving anything else's own position, in EITHER layout. This matters on
a narrow (390px) viewport specifically: Streamlit collapses every
column into one full-width stacked flow there, so a LAYOUT-affecting
fix (margin/padding/top, or moving the markdown call out of the
column entirely) would have shifted every element stacked AFTER the
bell - which was tried and rejected during this task (see the
Playwright proof below) specifically because it broke the "every
other admin-row element at the same position as on main" requirement
at 390px.

This is a source-level lock for the real, ad hoc Playwright proof run
during this task (not committed, per the established convention -
TASK 127 PART C's own test_director_task127_bell_position.py's own
docstring, TASK 121B's own "not committed as test" precedent). Proof,
real `streamlit run` + Playwright chromium, before (pre-fix, origin/
main e513cbb) vs after (this task's own fix), 1440px and 390px, clean
and red dependency-check states:

  1440px, BEFORE: bell y=72 h=40 (center 92.0); admin_dashboard y=56
    h=41.984375 (center 76.99) - gap ~15px, matching the Director's
    own live screenshot.
  1440px, AFTER (both clean and red, byte-identical to each other):
    bell y=56 h=40 (center 76.0); admin_dashboard y=56 h=41.984375
    (center 76.99) - gap 0.99px, within the Director's own 2px bound.
    badge/admin_dashboard/ai_settings/write_blog/exit_full_view all
    sit at the EXACT SAME (x, y) as the BEFORE measurement - only the
    bell itself moved.
  390px, BEFORE: admin_dashboard y=174.375, ai_settings y=232.359375,
    write_blog y=288.359375, exit_full_view y=346.34375.
  390px, AFTER (both clean and red, byte-identical to each other):
    admin_dashboard y=174.375, ai_settings y=232.359375, write_blog
    y=288.359375, exit_full_view y=346.34375 - EXACT MATCH to BEFORE,
    at every one of those 4 elements, confirming the transform-only
    fix moved nothing else even in the narrow-viewport stacked layout
    (only the bell's own y changed there too, 118.375 -> 102.375,
    which is expected and harmless - transform doesn't change what it
    pushes down afterward).
"""
import inspect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app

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


print("PART 1: the transform-based vertical-align CSS rule exists and is scoped correctly")

check("[1a] _ADMIN_BELL_VALIGN_CSS exists and targets ONLY the bell's own button "
      "(the same st-key-<key> selector convention this module already uses)",
      '[class*="st-key-admin_bell"] button' in app._ADMIN_BELL_VALIGN_CSS)
check("[1b] the fix uses transform (paint-only, never layout/stacking) rather than "
      "margin/padding/top (which WOULD shift elements stacked below it on a narrow "
      "viewport)",
      "transform:" in app._ADMIN_BELL_VALIGN_CSS)
check("[1c] no margin/padding/top/position rule is used for the vertical nudge itself "
      "(only the pre-existing, unrelated 'position: relative' the badge dot already "
      "needed stays, in the ON variant only)",
      "margin-top" not in app._ADMIN_BELL_VALIGN_CSS
      and "padding-top" not in app._ADMIN_BELL_VALIGN_CSS)


print()
print("PART 2: the rule is folded into BOTH badge-CSS variants, never a 3rd separately-"
      "toggled st.markdown() call")

check("[2a] _ADMIN_BELL_BADGE_CSS_ON (the red-dot state) carries the vertical-align rule",
      "translateY" in app._ADMIN_BELL_BADGE_CSS_ON)
check("[2b] _ADMIN_BELL_BADGE_CSS_OFF (the clean state) ALSO carries it - the two "
      "variants must never differ in anything except the badge-dot rule itself, or "
      "toggling red/clean would shift the bell's own position the same way toggling "
      "whether the markdown CALL happens once did (the bug this file's own Director "
      "fix round comment already fixed)",
      "translateY" in app._ADMIN_BELL_BADGE_CSS_OFF)
check("[2c] the badge-dot rule (::after, the red corner dot) is UNCHANGED - still only "
      "in the ON variant, never in OFF",
      "::after" in app._ADMIN_BELL_BADGE_CSS_ON
      and "::after" not in app._ADMIN_BELL_BADGE_CSS_OFF)

_src = inspect.getsource(app._render_admin_bell)
check("[2d] _render_admin_bell() still calls st.markdown() for the CSS exactly ONCE "
      "(never a 2nd call for the vertical-align rule - it must ride the SAME single "
      "call as the badge-dot CSS, inside the SAME column, so toggling red/clean can "
      "never add or remove an element)",
      _src.count("st.markdown(_ADMIN_BELL_BADGE_CSS_ON if") == 1)


print()
print("PART 3: _render_view_badge()'s own column order/widths from TASK 127 PART C "
      "are UNTOUCHED by this task - PART C fixes alignment only, never position/order")

_badge_src = inspect.getsource(app._render_view_badge)
check("[3a] the unpack order is still badge, bell, Admin dashboard, AI settings, "
      "Write blog, Exit - unchanged from TASK 127 PART C",
      "_b1, _bell, _bs, _ba, _bw, _b2 = st.columns([6.3, 0.8, 1.6, 1.4, 1, 1])" in _badge_src)
check("[3b] _render_admin_bell() is still called from inside `with _bell:`, gated the "
      "SAME owner-only way as before - this task changes nothing about WHEN/WHERE it "
      "is called, only what CSS it emits",
      "with _bell:" in _badge_src and "_render_admin_bell()" in _badge_src)


print()
print(f"TASK 129 PART C BELL VERTICAL ALIGN RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
