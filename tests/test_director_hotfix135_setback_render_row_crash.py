"""
URGENT HOTFIX (Director-directed, owner-approved, 31 Dec 2026) - the
live Temporary setback tab crashed: temp_setback_render._render_
standard_cards() passed the WHOLE finer_industry dict (from top100_
render._finer_industry_by_ticker()) to top100_render._render_row(),
instead of that one ticker's own value - every other _render_row()
caller in top100_render.py passes finer_industry.get(row["ticker"]);
this one passed the bare dict, so _render_row()'s own _industry_tag_
html() call (which does finer_industry.strip() internally, expecting
a string or None) raised AttributeError: 'dict' object has no
attribute 'strip' for the FIRST rated company it tried to draw.

TASK 135's own test suite never exercised a rated card through the
REAL _render_row() (it mocked _render_row entirely to just record the
call args), which is exactly how this got through - this file calls
the real, unmocked _render_row() end to end.

No change to Top 200 rules, scores, ranking, or selection anywhere -
this is a display-only argument-passing fix.

Run: python3 tests/test_director_hotfix135_setback_render_row_crash.py
"""
import os
import sys
import tempfile
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_TESTVOL = tempfile.mkdtemp(prefix="hotfix135_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TESTVOL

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


import temp_setback_render as tsr  # noqa: E402
import top100_engine as te  # noqa: E402
import top100_render as tr  # noqa: E402
import top100_store as ts  # noqa: E402

_NOW = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)

_dims = {k: {"score": 4, "justification": "j", "source_period": "FY25"} for k in te.DIMENSION_KEYS}
ts.save_pool(
    [{"ticker": "RATEDCO", "company_name": "Rated Company Ltd", "universe": "S&P 500", "value_score": 80.0,
      "mos_pct": 40.0, "price": 10.0, "intrinsic_value": 14.0, "currency": "USD",
      "generated_at": _NOW.isoformat(), "pool_selection_rule": "freshest_v1"}],
    as_of=_NOW.strftime("%Y-%m-%d"),
)
ts.save_score(ticker="RATEDCO", quarter="RP2026-09-30-RATEDCO", model=te.MODEL_TOP100,
              rubric_version=te.RUBRIC_VERSION, dims=_dims, not_rated=False,
              inversion_scenario=None, inversion_severity=None, prompt="{}", raw_response="{}",
              market_structure="monopoly", one_foot_hurdle="yes", munger_quality="yes", big_wave="tailwind")

_enriched = {r["ticker"]: r for r in tr._enriched_pool()}
check("[1] RATEDCO is a genuinely RATED row (composite present, not not_rated) - the exact "
      "precondition _render_row() itself requires",
      _enriched["RATEDCO"].get("composite") is not None
      and not (_enriched["RATEDCO"].get("score_row") or {}).get("not_rated"))

# The real crash: calling _render_standard_cards() with a RATED entry
# and a genuinely non-empty finer_industry dict (so a bug that passes
# the whole dict instead of .get(ticker) actually has something in the
# dict to crash on, rather than happening to pass an empty one).
with mock.patch.object(tr, "_finer_industry_by_ticker",
                        return_value={"RATEDCO": "Specialty Chemicals", "OTHERCO": "Software"}), \
     mock.patch("streamlit.markdown"), mock.patch("streamlit.expander"), \
     mock.patch("streamlit.columns", return_value=(mock.MagicMock(), mock.MagicMock())):
    _raised = None
    try:
        tsr._render_standard_cards(
            [{"ticker": "RATEDCO", "company_name": "Rated Company Ltd"}], "en")
    except Exception as e:
        _raised = e
check("[2] _render_standard_cards() renders a RATED entry through the REAL (unmocked) "
      "top100_render._render_row() with NO exception - the exact crash reported live "
      "(AttributeError: 'dict' object has no attribute 'strip')",
      _raised is None)
if _raised is not None:
    print(f"       (raised: {type(_raised).__name__}: {_raised})")

# A not-rated entry through the real (unmocked) _not_rated_row_html()/
# _not_rated_row_detail() path, same real-render requirement.
with mock.patch.object(tr, "_finer_industry_by_ticker",
                        return_value={"RATEDCO": "Specialty Chemicals"}), \
     mock.patch.object(tr.top100_engine, "_build_best_by_ticker", return_value=({}, {})), \
     mock.patch("streamlit.markdown") as _mock_md:
    _raised2 = None
    try:
        tsr._render_standard_cards(
            [{"ticker": "NEVERPOOLED", "company_name": "Never Pooled Co"}], "en")
    except Exception as e:
        _raised2 = e
check("[3] _render_standard_cards() renders a NEVER-RATED entry through the REAL "
      "_not_rated_row_html()/_not_rated_row_detail() with no exception",
      _raised2 is None and _mock_md.called)

# The specific bug: finer_industry.get(ticker), never the bare dict.
_src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "temp_setback_render.py")).read()
check("[4] the fixed call site passes finer_industry.get(ticker), never the bare finer_industry dict, "
      "to top100_render._render_row()",
      "top100_render._render_row(rank, row, lang, finer_industry.get(ticker), "
      "top100_render.SORT_RESEARCH)" in _src)

print()
print(f"HOTFIX 135 RESULTS: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
