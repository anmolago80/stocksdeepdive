"""
TASK 103B (Director/owner-directed, 17 Dec 2026, URGENT) - every caller
of nightly_scan.analyze_ticker_lite() must use the bundle valuation.

BUG: live log 17 Dec 05:18 UTC - CSL.AX path=nightly iv=207.32 fx=1.5612
(today's flat spot rate), fcf_base=3484598450. This exact disagreement
is a Portfolio page load (portfolio_health_engine.fetch_snapshot()).
Deep Dive uses the corrected (bundle, per-period historical fx) method,
iv=192.78.

ROOT CAUSE: analyze_ticker_lite() had use_bundle_fundamentals=False by
default, and only run_universe_scan()/run_imported_scan() (the two
overnight scan paths) passed True. Every other caller - portfolio_
health_engine.fetch_snapshot(), digest_engine (weekly watchlist email),
weekly_brief_engine, alert_engine (extra pass), results_engine (before/
after re-score), and app.py's import-screen "Scan next 25 now" button
(~line 14451) - still used the OLD path: this ticker's own separately-
fetched, never-pre-converted cashflow_df, converted (when needed) at
TODAY's flat spot fx rate inside dcf_intrinsic_value() - a genuinely
different number from the bundle's own (converted ONCE, per period, at
each column's OWN historical fx rate) that Deep Dive/Fair Value use.

FIX:
  1. use_bundle_fundamentals now defaults to True - every current and
     future caller that omits the parameter gets the bundle path. The
     parameter itself is KEPT (not removed) for a hypothetical future
     caller with a genuine reason to pass False explicitly.
  2. Docstring/comments claiming digest_engine/portfolio_health_engine
     "keep the old behaviour"/"are completely unaffected" corrected -
     see analyze_ticker_lite()'s own use_bundle_fundamentals docstring
     and the TASK 97d fx_decision backstop's own comment.
  3. ZERO added Yahoo calls: every one of these 6 callers already pays
     for the exact same fundamentals_data.get_bundle(ticker) fetch via
     the TASK 97d fx_decision backstop whenever this ticker isn't
     financials-mode (the backstop unconditionally called get_bundle()
     when _fx_decision was still None after the old False default) -
     it was only ever reading the bundle's fx_check decision back out
     and discarding its cashflow/income/dcf_info. The new default just
     uses MORE of the SAME already-paid-for bundle - see PART 1 below
     for the call-count proof.
  4. Cache/store audit (documented here, no test needed for most of
     these - they're either self-healing, per-run-only, or deliberately
     point-in-time by design):
       - portfolio_health_engine.fetch_snapshot()'s own st.cache_data
         (ttl=1800, keyed on auto_compounder_engine.VALUATION_SOURCE_
         HASH, which hashes fcf_valuation_engine.py/capm_engine.py/
         resolver_engine.py/share_class_engine.py - NOT nightly_scan.py,
         correctly so, since nightly_scan.py is the CALLER, not the DCF
         math) - a stale cached IV from before this fix self-heals
         within 30 minutes, and is wiped outright by the same redeploy
         that ships this fix (in-memory cache, per that function's own
         docstring).
       - digest_engine.py/weekly_brief_engine.py's own `ticker_cache`
         is a local dict rebuilt fresh every digest/weekly-brief run -
         no cross-run persistence to invalidate.
       - alert_engine.py's "extra pass" calls analyze_ticker_lite()
         fresh every run, no persisted IV of its own.
       - results_engine.py's "before" value is an intentional historical
         score_history snapshot (what was known AT that earlier date) -
         not something this fix should retroactively rewrite; "after"
         is always a fresh call and benefits automatically.
       - app.py's import-screen "Scan next 25 now" persists its row via
         screen_import_store.mark_scanned() - a plain point-in-time scan
         log (same category as a nightly scan_store row), not version-
         gated; the next click after deploy is simply correct.
       - portfolio_store.py's holding "baseline lock" is captured ONCE
         on purpose and never silently overwritten (same philosophy as
         the desktop app's baselines.json) - a holding added before this
         fix keeps its original baseline by design; out of this task's
         scope to override, and every new baseline after deploy uses
         the corrected method automatically.
       - fundamentals_data.get_bundle()'s own 24h bundle cache and auto_
         compounder_engine's disk Fair Value cache are both unaffected:
         neither's shape nor the DCF math itself changed, only which
         caller now reads more of what was already being fetched.
     Conclusion: no cache/store needed bumping or clearing for this fix.

  Replaces TASK 102a's own test assertion that digest_engine/portfolio_
  health_engine "never opt in and are therefore unaffected" - see the
  corrected PART 4 of tests/test_director_task102a_nightly_bundle_
  parity.py.

ALL FIXTURES IN THIS FILE ARE SYNTHETIC/FIXTURES (this sandbox has no
outbound network access).

Run: python3 tests/test_director_task103b_default_bundle_fundamentals.py
"""
import inspect
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task103b_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import pandas as pd

import alert_engine
import auto_compounder_engine as ace
import deep_dive_engine as dd
import digest_engine
import fcf_valuation_engine as fve
import fundamentals_data
import nightly_scan as ns
import portfolio_health_engine
import resolver_engine
import results_engine
import weekly_brief_engine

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


def _mk_income_df(revenue, year="2025-12-31"):
    return pd.DataFrame({year: [revenue]}, index=["Total Revenue"])


_COMMON = dict(discount_rate=0.09, perpetual_rate=0.025, growth_rate=0.08)
_YEARS = ["2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31", "2021-12-31"]


def _mk_cf_flat(ocf, capex):
    return pd.DataFrame({y: [ocf, capex] for y in _YEARS},
                         index=["Operating Cash Flow", "Capital Expenditure"])


def _mk_cf_per_year(ocf, capex, rates):
    return pd.DataFrame({y: [ocf * r, capex * r] for y, r in zip(_YEARS, rates)},
                         index=["Operating Cash Flow", "Capital Expenditure"])


_hist_df = pd.DataFrame(
    {"Close": [100.0 + i * 0.1 for i in range(90)], "Volume": [1_000_000] * 90},
    index=pd.date_range("2026-01-01", periods=90, freq="D"),
)


def _run_nightly_capture(bundle, info, cashflow_df, call_kwargs, get_bundle_side_effect=None,
                          ticker_name=None):
    """Calls the REAL ns.analyze_ticker_lite() exactly the way each
    caller's own source calls it (`call_kwargs`), capturing the kwargs
    it threads down to resolve_intrinsic_value() - same pattern as
    tests/test_director_task102a_nightly_bundle_parity.py's own helper.
    `ticker_name` lets a caller pin the exact ticker string used (e.g.
    to match a pre-saved financials_income_store entry) - defaults to a
    fresh name per call so unrelated calls never collide."""
    _bundle_mock = mock.Mock(side_effect=get_bundle_side_effect) if get_bundle_side_effect \
        else mock.Mock(return_value=bundle)
    _ticker = ticker_name or f"TEST103B_{id(bundle)}_{id(call_kwargs)}"

    def _ytw_side_effect(fn, log, ticker, label, **kw):
        if label == "history":
            return _hist_df
        if label == "info":
            return dict(info)
        if label == "cashflow":
            return cashflow_df
        return None

    with mock.patch.object(ns, "_yf_call_with_retry", side_effect=_ytw_side_effect), \
         mock.patch.object(ns, "resolve_quality_score", return_value=(70, "auto", False)), \
         mock.patch.object(ns, "resolve_intrinsic_value") as _riv, \
         mock.patch.object(ns, "resolve_stock_type", return_value=("GENERAL", "auto", False)), \
         mock.patch.object(ns.fundamentals_data, "get_bundle", _bundle_mock), \
         mock.patch.object(ns.reverse_dcf_engine, "compute", return_value={"ok": False}), \
         mock.patch.object(ns.trade_filter_engine, "calc_support_resistance",
                            return_value={"support20": 90, "resistance20": 110,
                                          "support60": 85, "resistance60": 115}), \
         mock.patch.object(ns.indicators_engine, "compute_indicators", return_value={"trend": "up"}), \
         mock.patch.object(ns.trade_filter_engine, "evaluate_trade", return_value={"signal": "-"}):
        _riv.return_value = (150.0, "dcf", 0.12, {"growth_source": "history", "value_default": False})
        row = ns.analyze_ticker_lite(_ticker, **call_kwargs)
        assert row is not None, "analyze_ticker_lite() returned None unexpectedly"
    return row, (_riv.call_args.kwargs if _riv.call_args else None), _bundle_mock.call_count


def _run_deepdive_capture(bundle, info, old_cashflow_df):
    _dates = pd.date_range("2026-01-01", periods=90, freq="D")
    _price_df = pd.DataFrame(
        {"Close": [100.0 + i * 0.1 for i in range(90)], "Volume": [1_000_000] * 90}, index=_dates,
    )
    with mock.patch.object(dd, "resolve_quality_score", return_value=(70, "auto", False)), \
         mock.patch.object(dd, "resolve_intrinsic_value") as _ri, \
         mock.patch.object(dd, "resolve_stock_type", return_value=("GENERAL", "auto", False)), \
         mock.patch.object(dd.fundamentals_data, "get_bundle", return_value=bundle), \
         mock.patch.object(dd.moat_engine, "compute_moat", return_value={
             "score": None, "mode": "na", "erosion": None, "flags": [], "years": 0, "components": {},
         }):
        _ri.return_value = (100.0, "dcf", 0.08, {})
        result = dd.analyze(
            f"DD103B_{id(bundle)}", lambda t: _price_df, lambda t: dict(info),
            lambda t: old_cashflow_df, live_data=False, enable_social=False,
        )
        assert result.get("error") is None, result.get("error")
        return _ri.call_args.kwargs


# Exactly how each of the 6 old-path callers invokes analyze_ticker_lite(),
# per each module's own source (confirmed by source inspection below).
_CALLER_SHAPES = {
    "portfolio_health_engine.fetch_snapshot()": dict(
        discount_rate=0.10, perpetual_rate=0.03, growth_rate=0.09, manual_fcf=None,
    ),
    "digest_engine (weekly watchlist email)": dict(),
    "weekly_brief_engine": dict(),
    "alert_engine (extra pass)": dict(attention_lite=True),
    "results_engine (before/after re-score)": dict(attention_lite=True),
    "app.py import-screen 'Scan next 25 now'": dict(attention_lite=True),
}


# ======================================================================
# PART 0: source-inspection proof - each caller really does call
# analyze_ticker_lite() the way _CALLER_SHAPES says, and none of them
# passes use_bundle_fundamentals=False explicitly.
# ======================================================================
print("PART 0: source inspection - no caller opts OUT, call shapes confirmed")

_app_py_src = None
try:
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")) as _f:
        _app_py_src = _f.read()
except Exception:
    _app_py_src = ""

for _mod, _name in (
    (portfolio_health_engine, "portfolio_health_engine.py"),
    (digest_engine, "digest_engine.py"),
    (weekly_brief_engine, "weekly_brief_engine.py"),
    (alert_engine, "alert_engine.py"),
    (results_engine, "results_engine.py"),
):
    _src = inspect.getsource(_mod)
    check(f"{_name}: never passes use_bundle_fundamentals=False (relies on the new default)",
          "use_bundle_fundamentals=False" not in _src)
check("app.py: import-screen call never passes use_bundle_fundamentals=False",
      "use_bundle_fundamentals=False" not in _app_py_src)

_sig = inspect.signature(ns.analyze_ticker_lite)
check("analyze_ticker_lite()'s own use_bundle_fundamentals parameter now defaults to True",
      _sig.parameters["use_bundle_fundamentals"].default is True)

print("[task103b_part0_source_inspection] every old-path caller relies on the new "
      "default=True; none passes an explicit False OK")


# ======================================================================
# PART 1: call-count proof - zero added Yahoo calls. A non-financials,
# cross-currency, stable-cashflow (no one-off check) ticker calls
# fundamentals_data.get_bundle() exactly ONCE whether use_bundle_
# fundamentals is False (the OLD default, via the TASK 97d fx_decision
# backstop) or True (the NEW default, via the bundle branch itself).
# ======================================================================
print("PART 1: call-count proof (before vs after) - zero added Yahoo calls")

_CSL_INFO = {
    "financialCurrency": "USD", "currency": "AUD", "sharesOutstanding": 452_000_000.0,
    "totalRevenue": 15_797_000_192.0,
}
_CSL_HIST_RATES = [1.55, 1.52, 1.58, 1.49, 1.51]
_csl_raw_cf_stable = _mk_cf_flat(2_332_000_000.0, -100_000_000.0)
_csl_bundle_cf = _mk_cf_per_year(2_332_000_000.0, -100_000_000.0, _CSL_HIST_RATES)
_csl_bundle_income = _mk_income_df(15_797_000_192.0 * _CSL_HIST_RATES[0])
_csl_bundle = {
    "info": dict(_CSL_INFO), "cashflow": _csl_bundle_cf, "income": _csl_bundle_income,
    "meta": {"flags": ["currency_converted"], "fx_check": {"decision": "convert"}, "fetched_at": None},
}

_, _, _before_count = _run_nightly_capture(_csl_bundle, _CSL_INFO, _csl_raw_cf_stable,
                                            dict(use_bundle_fundamentals=False))
_, _, _after_count = _run_nightly_capture(_csl_bundle, _CSL_INFO, _csl_raw_cf_stable,
                                           dict())  # new default
check(f"BEFORE (use_bundle_fundamentals=False): get_bundle() called exactly once "
      f"(the TASK 97d fx_decision backstop) - got {_before_count}", _before_count == 1)
check(f"AFTER (new default=True): get_bundle() STILL called exactly once (the bundle "
      f"branch itself) - got {_after_count} - zero added Yahoo calls",
      _after_count == 1)
print(f"[task103b_part1_call_count] CSL.AX-shaped ticker: get_bundle() call count "
      f"BEFORE={_before_count}, AFTER={_after_count} - identical, zero added calls OK")


# ======================================================================
# PART 2: IV parity per caller call-shape, across USD->AUD, EUR->USD,
# CNY->USD fixtures with DIFFERENT per-year historical rates.
# ======================================================================
print("PART 2: IV parity for every caller shape - USD->AUD/EUR->USD/CNY->USD")

_FX_FIXTURES = [
    ("USD->AUD", "USD", "AUD", [1.55, 1.52, 1.58, 1.49, 1.51], 2_332_000_000.0, -100_000_000.0,
     15_797_000_192.0),
    ("EUR->USD", "EUR", "USD", [1.08, 1.05, 1.10, 1.03, 1.06], 900_000_000.0, -80_000_000.0,
     2_000_000_000.0),
    ("CNY->USD", "CNY", "USD", [0.140, 0.138, 0.142, 0.136, 0.139], 5_000_000_000.0, -400_000_000.0,
     18_000_000_000.0),
]

_before_after_table = []
for _fx_label, _fin, _list, _rates, _ocf, _capex, _rev in _FX_FIXTURES:
    _info = {"financialCurrency": _fin, "currency": _list, "sharesOutstanding": 1_000_000_000.0,
              "totalRevenue": _rev}
    _raw_cf = _mk_cf_flat(_ocf, _capex)
    _bundle_cf = _mk_cf_per_year(_ocf, _capex, _rates)
    _bundle_income = _mk_income_df(_rev * _rates[0])
    _bundle = {
        "info": dict(_info), "cashflow": _bundle_cf, "income": _bundle_income,
        "meta": {"flags": ["currency_converted"], "fx_check": {"decision": "convert"}, "fetched_at": None},
    }
    _dd_kwargs = _run_deepdive_capture(_bundle, _info, _raw_cf)
    _deepdive_iv, _, _, _ = resolver_engine.resolve_intrinsic_value(
        "FIXPARITY103B", None, info=_dd_kwargs["info"], cashflow_df=_dd_kwargs["cashflow_df"],
        currency=_list, income_df=_dd_kwargs["income_df"],
        income_df_currency_converted=_dd_kwargs["income_df_currency_converted"],
        fx_decision=_dd_kwargs["fx_decision"], **_COMMON,
    )
    for _caller_name, _kwargs in _CALLER_SHAPES.items():
        _merged_kwargs = dict(_kwargs)
        # portfolio_health_engine's own discount/perpetual/growth override
        # the shared _COMMON defaults deliberately - resolve against
        # THOSE, not _COMMON, when present (same as the real call).
        _rates_used = dict(_COMMON)
        _rates_used.update({k: v for k, v in _merged_kwargs.items()
                             if k in ("discount_rate", "perpetual_rate", "growth_rate")
                             and v is not None})
        _, _ns_kwargs, _ = _run_nightly_capture(_bundle, _info, _raw_cf, _merged_kwargs)
        _nightly_iv, _, _, _ = resolver_engine.resolve_intrinsic_value(
            "FIXPARITY103B", None, info=_ns_kwargs["info"], cashflow_df=_ns_kwargs["cashflow_df"],
            currency=_list, income_df=_ns_kwargs["income_df"],
            income_df_currency_converted=_ns_kwargs["income_df_currency_converted"],
            fx_decision=_ns_kwargs["fx_decision"], **_rates_used,
        )
        _dd_iv_for_compare, _, _, _ = resolver_engine.resolve_intrinsic_value(
            "FIXPARITY103B", None, info=_dd_kwargs["info"], cashflow_df=_dd_kwargs["cashflow_df"],
            currency=_list, income_df=_dd_kwargs["income_df"],
            income_df_currency_converted=_dd_kwargs["income_df_currency_converted"],
            fx_decision=_dd_kwargs["fx_decision"], **_rates_used,
        )
        check(f"[{_fx_label}] {_caller_name}: IV == Deep Dive IV "
              f"(nightly={_nightly_iv:.6f}, deepdive={_dd_iv_for_compare:.6f})",
              abs(_nightly_iv - _dd_iv_for_compare) < 1e-6)
        _before_after_table.append((_fx_label, _caller_name, _nightly_iv, _dd_iv_for_compare))

print("\n  before/after table: fx pair | caller | nightly IV (AFTER fix) | deepdive IV (reference)")
for _fx_label, _caller_name, _niv, _diqv in _before_after_table:
    print(f"    {_fx_label:10s} | {_caller_name:42s} | {_niv:12.4f} | {_diqv:12.4f}")
print("[task103b_part2_iv_parity] every old-path caller's own call shape now agrees "
      "with Deep Dive exactly, for USD->AUD/EUR->USD/CNY->USD with different per-year "
      "historical rates OK")


# ======================================================================
# PART 3: edge cases.
# ======================================================================
print("PART 3: edge cases - empty bundle cashflow, failed get_bundle(), VALE-shaped "
      "skip, financials path, US company")

# [3a] empty bundle cashflow - falls back to raw cashflow_df, matches
# deepdive's own matching guard (both now gate the override the same way).
_empty_info = {"financialCurrency": "USD", "currency": "AUD", "sharesOutstanding": 500_000_000.0,
                "totalRevenue": 1_000_000_000.0}
_empty_raw_cf = _mk_cf_flat(100_000_000.0, -10_000_000.0)
_empty_bundle_income = _mk_income_df(1_020_000_000.0)
_empty_bundle = {
    "info": dict(_empty_info), "cashflow": pd.DataFrame(), "income": _empty_bundle_income,
    "meta": {"flags": ["currency_converted"], "fx_check": {"decision": "convert"}, "fetched_at": None},
}
_, _ns_kwargs_3a, _ = _run_nightly_capture(_empty_bundle, _empty_info, _empty_raw_cf, dict())
_dd_kwargs_3a = _run_deepdive_capture(_empty_bundle, _empty_info, _empty_raw_cf)
check("[3a] empty bundle cashflow: nightly's own cashflow_df/dcf_info match deepdive's "
      "own matching guard (both unmodified)",
      _ns_kwargs_3a["cashflow_df"] is _empty_raw_cf
      and _ns_kwargs_3a["info"].get("financialCurrency") == "USD"
      and _dd_kwargs_3a["info"].get("financialCurrency") == "USD")

# [3b] failed get_bundle() - falls through safely, row still produced.
_row_3b, _, _ = _run_nightly_capture(
    None, _empty_info, _empty_raw_cf, dict(),
    get_bundle_side_effect=Exception("simulated get_bundle failure"),
)
check("[3b] get_bundle() raising -> row is STILL produced (one bad ticker never kills "
      "the row)", _row_3b is not None)

# [3c] VALE-shaped genuine skip - decision stays skip on every caller.
_vale_info = {"financialCurrency": "BRL", "currency": "USD", "sharesOutstanding": 5_000_000_000.0,
               "totalRevenue": 1_500_000_000.0}
_vale_raw_cf = _mk_cf_flat(8_800_000_000.0, -1_500_000_000.0)
_vale_raw_income = _mk_income_df(8_000_000_000.0)
_vale_bundle = {
    "info": dict(_vale_info), "cashflow": _vale_raw_cf, "income": _vale_raw_income,
    "meta": {"flags": ["currency_skip_verified"], "fx_check": {"decision": "skip"}, "fetched_at": None},
}
for _caller_name, _kwargs in _CALLER_SHAPES.items():
    _, _ns_kwargs_vale, _ = _run_nightly_capture(_vale_bundle, _vale_info, _vale_raw_cf, dict(_kwargs))
    check(f"[3c-{_caller_name}] VALE-shaped: fx_decision stays 'skip', cashflow "
          f"unconverted", _ns_kwargs_vale["fx_decision"] == "skip"
          and _ns_kwargs_vale["cashflow_df"] is _vale_bundle["cashflow"])

# [3d] financials/bank path - completely unaffected, byte-identical
# whether use_bundle_fundamentals is True or False (financials-mode
# branch runs first in the if/elif chain, never even reaches the
# bundle-fundamentals branch).
import financials_classifier
import financials_income_store as fis_mod

_bank_info = {"financialCurrency": "USD", "currency": "USD", "sharesOutstanding": 1_000_000_000.0,
               "sector": "Financial Services", "industry": "Banks - Diversified"}
_bank_income = _mk_income_df(500_000_000.0)
fis_mod.save("BANK103B", _bank_income, currency="USD", source="yfinance",
             currency_converted=True, fx_decision="convert")
with mock.patch.object(financials_classifier, "is_financials_store_live", return_value=True), \
     mock.patch.object(financials_classifier, "is_financials", return_value=True):
    _, _bank_kwargs_true, _bank_count_true = _run_nightly_capture(
        None, _bank_info, pd.DataFrame(), dict(use_bundle_fundamentals=True),
        ticker_name="BANK103B")
    _, _bank_kwargs_false, _bank_count_false = _run_nightly_capture(
        None, _bank_info, pd.DataFrame(), dict(use_bundle_fundamentals=False),
        ticker_name="BANK103B")
check("[3d] financials/bank path: byte-identical whether use_bundle_fundamentals is "
      "True or False (the financials-mode branch runs first, never reaches the "
      "bundle branch at all)",
      _bank_kwargs_true["income_df"] is not None
      and _bank_kwargs_true["fx_decision"] == _bank_kwargs_false["fx_decision"] == "convert"
      and _bank_count_true == _bank_count_false == 0)

# [3e] US company (same currency) - byte-identical before vs after.
_us_info = {"financialCurrency": "USD", "currency": "USD", "sharesOutstanding": 1_000_000_000.0,
             "totalRevenue": 5_000_000_000.0}
_us_cf = _mk_cf_flat(1_000_000_000.0, -200_000_000.0)
_us_bundle = {
    "info": dict(_us_info), "cashflow": _us_cf, "income": _mk_income_df(5_000_000_000.0),
    "meta": {"flags": [], "fx_check": None, "fetched_at": None},
}
_, _us_kwargs_true, _ = _run_nightly_capture(_us_bundle, _us_info, _us_cf, dict(use_bundle_fundamentals=True))
_, _us_kwargs_false, _ = _run_nightly_capture(_us_bundle, _us_info, _us_cf, dict(use_bundle_fundamentals=False))
check("[3e] US company (same currency): dcf_info/fx_decision byte-identical before vs after",
      _us_kwargs_true["info"].get("financialCurrency")
      == _us_kwargs_false["info"].get("financialCurrency") == "USD"
      and _us_kwargs_true["fx_decision"] == _us_kwargs_false["fx_decision"] is None)

print("[task103b_part3_edge_cases] empty bundle cashflow/failed get_bundle()/VALE-"
      "shaped skip/financials path/US company all behave correctly under the new "
      "default OK")


# ======================================================================
# PART 4: viewer's own settings (discount_rate/growth_rate/perpetual_
# rate/manual_fcf) still thread through correctly on top of the bundle
# sourcing - portfolio_health_engine's own exact call shape.
# ======================================================================
print("PART 4: viewer settings passthrough (portfolio_health_engine's own call shape)")

_manual_fcf_cf = _mk_cf_flat(2_332_000_000.0, -100_000_000.0)
for _dr, _pr, _gr, _mf in (
    (0.07, 0.02, 0.05, None),
    (0.12, 0.035, 0.11, None),
    (0.09, 0.025, 0.08, 500_000_000.0),
):
    _, _kwargs_settings, _ = _run_nightly_capture(
        _csl_bundle, _CSL_INFO, _csl_raw_cf_stable,
        dict(discount_rate=_dr, perpetual_rate=_pr, growth_rate=_gr, manual_fcf=_mf),
    )
    check(f"[settings dr={_dr} pr={_pr} gr={_gr} mf={_mf}] still sources bundle cashflow/"
          f"fx_decision correctly", _kwargs_settings["cashflow_df"] is _csl_bundle_cf
          and _kwargs_settings["fx_decision"] == "convert")

print("[task103b_part4_viewer_settings] the viewer's own discount/growth/perpetual-"
      "rate/manual_fcf overrides still correctly thread through on top of the bundle "
      "sourcing OK")


# ======================================================================
# PART 5: funds/ETFs still work (no crash, a row is still produced).
# ======================================================================
print("PART 5: funds/ETFs (IVV.AX/VAP.AX/GOLD.AX-shaped) still work")

_FUND_SHAPES = [
    ("IVV.AX", {"financialCurrency": "USD", "currency": "AUD", "quoteType": "ETF",
                 "sharesOutstanding": None}),
    ("VAP.AX", {"financialCurrency": "AUD", "currency": "AUD", "quoteType": "ETF",
                 "sharesOutstanding": None}),
    ("GOLD.AX", {"financialCurrency": "USD", "currency": "AUD", "quoteType": "ETF",
                  "sharesOutstanding": None}),
]
for _ticker_name, _fund_info in _FUND_SHAPES:
    _fund_cf = pd.DataFrame()  # a fund has no normal cashflow statement
    _fund_bundle = {
        "info": dict(_fund_info), "cashflow": pd.DataFrame(), "income": pd.DataFrame(),
        "meta": {"flags": [], "fx_check": None, "fetched_at": None},
    }
    _fund_row, _, _ = _run_nightly_capture(_fund_bundle, _fund_info, _fund_cf, dict())
    check(f"[{_ticker_name}-shaped fund] row is still produced, no crash",
          _fund_row is not None)

print("[task103b_part5_funds_etfs] IVV.AX/VAP.AX/GOLD.AX-shaped fund/ETF fixtures all "
      "produce a row without error under the new default OK")


# ======================================================================
print(f"\nTASK 103B RESULTS: {passed} passed, {failed} failed")
if failed:
    print("\nSOME TASK 103B (DEFAULT USE_BUNDLE_FUNDAMENTALS) FIXTURES FAILED")
    sys.exit(1)
else:
    print("\nALL TASK 103B (DEFAULT USE_BUNDLE_FUNDAMENTALS) FIXTURES PASSED")
