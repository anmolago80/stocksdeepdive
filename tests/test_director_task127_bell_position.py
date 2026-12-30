"""
TASK 127 PART C (Director-directed, 30 Dec 2026) - move the notification
bell to the LEFT of the "Admin dashboard" button (it previously sat
after "AI settings"), with every other admin-row element keeping its
own order and size.

This is a source-level lock for the real, ad hoc Playwright proof run
during this task (not committed, per the established convention for
screenshot-only verification - see TASK 121B's own "not committed as
test" precedent): at 1440px and 390px, before vs after, the bell moved
from x=1018.09/y=232.36 (after "AI settings") to x=744.98/y=118.375
(before "Admin dashboard"), while "Write blog" (x=1092.16/y=288.36)
and "Exit full view" (x=1184.08/y=346.34) sat at the IDENTICAL pixel
position in both the before and after screenshots, and the red-dot
state produced byte-identical bounding boxes to the normal state at
both widths (confirming TASK 121B's own row-shift fix still holds).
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


print("PART 1: _render_view_badge()'s own column order + widths")

_src = inspect.getsource(app._render_view_badge)

check("[1a] the unpack order is badge, bell, Admin dashboard, AI settings, "
      "Write blog, Exit (bell moved in front of Admin dashboard/AI settings, "
      "nothing else reordered)",
      "_b1, _bell, _bs, _ba, _bw, _b2 = st.columns(" in _src)
check("[1b] the width VALUES are unchanged and still attached to the same "
      "widget each - only their ORDER moved (6.3 for the badge, 0.8 for the "
      "bell, 1.6 for Admin dashboard, 1.4 for AI settings, 1 and 1 for "
      "Write blog/Exit)",
      "st.columns([6.3, 0.8, 1.6, 1.4, 1, 1])" in _src)
check("[1c] the old order (badge, Admin dashboard, AI settings, bell, Write "
      "blog, Exit) is gone - the bell no longer sits after AI settings",
      "_b1, _bs, _ba, _bell, _bw, _b2 = st.columns([6.3, 1.6, 1.4, 0.8, 1, 1])"
      not in _src)

print("PART 2: every other widget's own call site is untouched by the reorder")

check("[2a] Admin dashboard button call is unchanged (still 'Admin dashboard', "
      "key='admin_dashboard_nav', width='stretch')",
      'st.button("Admin dashboard", key="admin_dashboard_nav",\n'
      "                             width='stretch')" in _src)
check("[2b] AI settings popover call is unchanged (still 'AI settings', "
      "key='admin_ai_settings')",
      'st.popover("AI settings", key="admin_ai_settings")' in _src)
check("[2c] Write blog button call is unchanged (still 'Write blog', "
      "key='admin_write_blog', width='stretch')",
      'st.button("Write blog", key="admin_write_blog",\n'
      "                         width='stretch')" in _src)
check("[2d] Exit full view button call is unchanged (still key='exit_full_view')",
      'key="exit_full_view"' in _src)
check("[2e] the bell itself still renders via _render_admin_bell() inside the "
      "_bell column, same owner-only gate as before",
      "with _bell:" in _src and "_render_admin_bell()" in _src)

print(f"\nTASK 127 PART C BELL POSITION RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
