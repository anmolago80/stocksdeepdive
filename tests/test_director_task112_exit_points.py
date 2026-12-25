"""
TASK 112 (Director-directed, 25 Dec 2026) - owner-only exit points on the
Research page: exit price = the owner's own DCF x a multiple set by his
own quality grade, shown to nobody else and feeding nothing else.

Real .xlsx fixtures go through the real build_compounder_data.build() and
TASK 113's real merge; the pages are the real app.py/compounder_ui.py
renderers in Streamlit's AppTest. Only prices and the signed-in email are
stubbed. The "never public" checks are mostly differential: the same data
with and without grades has to give byte-identical public output, because
searching the output for a one-letter grade would prove nothing.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task112_exit_points.py
"""
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

TESTVOL = tempfile.mkdtemp(prefix="task112_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL
os.environ["SCHEDULER_ENABLED"] = "false"
for _k in ("ANTHROPIC_API_KEY", "PAYWALL_ENABLED", "SIGNIN_WALL_LIVE"):
    os.environ.pop(_k, None)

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


import openpyxl
from openpyxl.comments import Comment
from openpyxl.utils import column_index_from_string as col_idx, get_column_letter

import build_compounder_data as bcd
import currency_format
import exit_points as ep
import i18n

bcd.fundamentals_data.get_bundle = lambda ticker: None
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)


def days_ago(n, now=NOW):
    return (now - timedelta(days=n)).isoformat()


def near(a, b):
    return a is not None and abs(a - b) < 1e-9


def fresh_volume():
    vol = tempfile.mkdtemp(prefix="vol_", dir=TESTVOL)
    os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = vol
    return vol


def workbook(tickers, dcf, grades=None, header="Exit grade", col="DV", drop_header=None):
    """`dcf`/`grades`: {ticker: value}. grades=None -> no grade column at
    all. `drop_header`: blank out one Company Potential header."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    periods = ["TTM"] + [str(y) for y in range(2025, 2015, -1)]
    for sheet in bcd.TICKER_COL:
        ws, tcol = wb.create_sheet(sheet), bcd.TICKER_COL[sheet]
        for c in range(1, 125):
            ws.cell(row=2, column=c, value=None if c == tcol else periods[c % 11])
            ws.cell(row=3, column=c,
                    value="Ticker" if c == tcol else f"{sheet} col {get_column_letter(c)}")
            for i, t in enumerate(tickers):
                ws.cell(row=4 + i, column=c, value=t if c == tcol else float(100 + i * 1000 + c))
    sa = wb["Stock Analysis"]
    sa["BU2"] = "Share Price Growth"
    sa["CD3"] = "10y Average"
    sa["J3"].comment = Comment("What it means", "Andrew")
    iv = wb["IV2BV"]
    for start, head in (("I", "Free Cash Flow"), ("AE", "Book Value Per Share")):
        for n in range(11):
            iv.cell(row=3, column=col_idx(start) + n, value=head)
            iv.cell(row=2, column=col_idx(start) + n, value=periods[n])
    for i, t in enumerate(tickers):
        wb["Valuation"][f"P{4 + i}"] = dcf.get(t)
    cp = wb["Company Potential"]
    for letter, head in ([(l, h) for l, h, _, _ in bcd.COMPANY_POTENTIAL_HML]
                         + [(l, h) for l, h, _ in bcd.COMPANY_POTENTIAL_YESNO]
                         + [(l, h) for _, cs in bcd.COMPANY_POTENTIAL_TEXT_GROUPS for l, h, _ in cs]):
        cp[f"{letter}3"] = head
        for i, t in enumerate(tickers):
            cp[f"{letter}{4 + i}"] = f"{t} {letter} text"
    if drop_header:
        cp[f"{drop_header}3"] = None
    if grades is not None:
        cp[f"{col}3"] = header
        # A comment turns any column into an ordinary public metric.
        cp[f"{col}3"].comment = Comment("My private grade", "Andrew")
        for i, t in enumerate(tickers):
            cp[f"{col}{4 + i}"] = grades.get(t)
    pc = wb.create_sheet("Price Calc")
    for c in range(2, 123):
        pc.cell(row=2, column=c, value=f"20{c // 12 + 16:02d}-{c % 12 + 1:02d}-01")
        for i in range(len(tickers)):
            pc.cell(row=3 + i, column=c, value=float(100 + c))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build(book):
    return json.loads(json.dumps(bcd.build(io.BytesIO(book))))


def upload(book, name):
    return bcd.apply_rebuild(bcd.build(io.BytesIO(book)), name, book)


def grades_of(data):
    return (data.get("owner_only") or {}).get("exit_grade")


def same_but(data, **drop):
    return {k: v for k, v in data.items() if k not in ("generated_at", "owner_only")}


# ======================================================================
print("PART 1: the grade is read by header text")
# ======================================================================
T = ["CSL.AX", "AAPL", "BP.L", "NOTE.AX"]
DCF = {"CSL.AX": 100.0, "AAPL": 200.0, "BP.L": 4.0, "NOTE.AX": 10.0}
GRADES = {"CSL.AX": "A", "AAPL": "b", "BP.L": " C ", "NOTE.AX": None}
WANT = {"CSL.AX": "A", "AAPL": "B", "BP.L": "C"}
PLAIN = build(workbook(T, DCF))
LAST = build(workbook(T, DCF, GRADES))
check("[1a] after the last used column; lower case and spaces accepted, blank = no entry",
      grades_of(LAST) == WANT)
check("[1b] found wherever the column sits (DZ, with a gap; and DN, mid-sheet)",
      grades_of(build(workbook(T, DCF, GRADES, col="DZ"))) == WANT
      and grades_of(build(workbook(T, DCF, GRADES, col="DN"))) == WANT)
check("[1c] header matched whatever its case and spacing",
      all(grades_of(build(workbook(T, DCF, GRADES, header=h))) == WANT
          for h in ("EXIT GRADE", " exit  grade ", "ExitGrade")))
check("[1d] no such column -> no owner_only key at all, and no warning about it",
      "owner_only" not in PLAIN and not any("xit grade" in w for w in PLAIN["build_warnings"]))
bad = build(workbook(T, DCF, {"CSL.AX": "D", "AAPL": "A+", "BP.L": 1, "NOTE.AX": "B"}))
check("[1e] anything but A/B/C is not set", grades_of(bad) == {"NOTE.AX": "B"})
check("[1f] the column changes nothing else build() returns, even though its header has a "
      "comment (which makes any other column a displayed metric)", same_but(LAST) == same_but(PLAIN))
check("[1g] DCF is the existing valuation_methods figure",
      bcd.exit_inputs(LAST, "AAPL")["dcf"] == 200.0
      == LAST["sections"]["Fair Value"]["valuation_methods"]["AAPL"]["dcf"])

# A renamed public header falls back to its old fixed letter. If the grade
# column has landed on that letter, it must not be read as that answer.
_l, _, _label, _ = bcd.COMPANY_POTENTIAL_HML[0]
fallback = build(workbook(T, DCF, GRADES, col=_l))
check("[1h] a public field falling back onto the grade's letter reads nothing, not the grade",
      grades_of(fallback) == WANT
      and not any(r["label"] == _label
                  for rs in fallback["sections"]["Company Potential"]["hml_ratings"].values() for r in rs))

# ======================================================================
print("\nPART 2: the arithmetic")
# ======================================================================
UP = days_ago(10)
r = ep.evaluate("B", 100.0, 120.0, UP, NOW)
check("[2a] B: 100 x 1.5 = 150; 120/100 = 1.2; 150/120 - 1 = 25%; approaching from 135",
      near(r["exit_price"], 150) and near(r["price_vs_iv"], 1.2)
      and near(r["rise_to_exit"], 0.25) and near(r["approach_price"], 135))
r = ep.evaluate("A", 40.0, 100.0, UP, NOW)
check("[2b] A: 40 x 2 = 80; 100/40 = 2.5; 80/100 - 1 = -20% (already past it)",
      near(r["exit_price"], 80) and near(r["price_vs_iv"], 2.5) and near(r["rise_to_exit"], -0.2))
r = ep.evaluate("C", 8.0, 5.0, UP, NOW)
check("[2c] C: 8 x 1 = 8; 5/8 = 0.625; 8/5 - 1 = 60%",
      near(r["exit_price"], 8) and near(r["price_vs_iv"], 0.625) and near(r["rise_to_exit"], 0.6))
check("[2d] the tunable numbers", (ep.MULTIPLES, ep.APPROACH_RATIO, ep.STALE_AFTER_DAYS)
      == ({"A": 2.0, "B": 1.5, "C": 1.0}, 0.90, 365))

# ======================================================================
print("\nPART 3: statuses, their boundaries and their priority")
# ======================================================================


def status(grade="B", dcf=100.0, price=100.0, up=UP):
    return ep.evaluate(grade, dcf, price, up, NOW)["status"]


# B on a 100 DCF: exit 150, so 89.9% = 134.85, 90% = 135, 99.9% = 149.85.
check("[3a] 89.9% of exit -> Far", status(price=134.85) == "Far")
check("[3b] exactly 90% -> Approaching", status(price=135.0) == "Approaching")
check("[3c] 99.9% -> Approaching", status(price=149.85) == "Approaching")
check("[3d] exactly 100% -> Exit zone", status(price=150.0) == "Exit zone")
check("[3e] above -> Exit zone", status(price=400.0) == "Exit zone")
_wrong = [(g, d / 100) for g, tenths in (("A", 20), ("B", 15), ("C", 10)) for d in range(10, 5000, 10)
          if status(g, d / 100, round(d * tenths / 1000, 4)) != "Exit zone"
          or status(g, d / 100, round(d * tenths * 9 / 10000, 5)) != "Approaching"]
check("[3f] both boundaries hold for every DCF from 0.10 to 50 (1.10 x 1.5 is "
      "1.6500000000000001 in floating point; a 1.65 price has still reached it)", _wrong == [])
check("[3g] a price just short of a boundary isn't rounded up to it",
      status(price=134.9999) == "Far" and status(price=149.9999) == "Approaching")
check("[3h] 364 days old -> not stale; 366 -> Stale",
      status(up=days_ago(364)) == "Far" and status(up=days_ago(366)) == "Stale")
check("[3i] DCF missing, zero, negative or not a number -> No DCF, no exit price",
      all(ep.evaluate("A", d, 5.0, UP, NOW)["status"] == "No DCF"
          and ep.evaluate("A", d, 5.0, UP, NOW)["exit_price"] is None
          for d in (None, 0, 0.0, -3.5, float("nan"), "12", True)))
check("[3j] an invalid or missing grade -> Set grade",
      all(status(grade=g) == "Set grade" for g in (None, "", "D", "AB", "A+", 1, [])))
check("[3k] no live price -> its own 'No price', with the exit price but no invented ratios",
      all((e := ep.evaluate("B", 100.0, p, UP, NOW))["status"] == "No price" and e["exit_price"] == 150
          and e["price"] is e["rise_to_exit"] is e["price_vs_iv"] is None for p in (None, 0, -1, float("nan"))))
check("[3l] priority: Set grade > No DCF > Stale > everything about the price",
      status(None, None, None, days_ago(900)) == "Set grade"
      and status("A", None, None, days_ago(900)) == "No DCF"
      and status("A", 1.0, None, days_ago(900)) == "Stale"
      and status("A", 1.0, 999.0, days_ago(900)) == "Stale")
check("[3m] an unknown upload date isn't called stale, and never crashes",
      all(status(up=u) == "Far" for u in (None, "", "nonsense", 5)))
check("[3n] a timestamp without a time zone is read as UTC",
      status(up="2025-12-20T00:00:00") == "Stale" and status(up="2025-12-26T00:00:00") == "Far")

# ======================================================================
print("\nPART 4: watchlist order and filter counts")
# ======================================================================
SPEC = {  # ticker: (grade, dcf, price, upload age in days)
    "FAR2": ("B", 100.0, 50.0, 1), "FAR1": ("B", 100.0, 130.0, 1),
    "APP2": ("B", 100.0, 136.0, 1), "APP1": ("B", 100.0, 149.0, 1),
    "EXIT2": ("B", 100.0, 151.0, 1), "EXIT1": ("B", 100.0, 300.0, 1),
    "OLD": ("A", 100.0, 500.0, 400), "NOPX": ("A", 100.0, None, 1),
    "NODCF": ("A", None, 5.0, 1), "NOGR": (None, 100.0, 5.0, 1)}
rows = [{"ticker": t, **ep.evaluate(g, d, p, days_ago(a), NOW)} for t, (g, d, p, a) in SPEC.items()]
ORDER = ["EXIT1", "EXIT2", "APP1", "APP2", "FAR1", "FAR2", "OLD", "NOPX", "NODCF", "NOGR"]
check("[4a] every status is in the fixture", {x["status"] for x in rows} == set(ep.STATUS_ORDER))
check("[4b] exit zone, approaching, far (each by rise to exit), stale, no price, no DCF, set grade",
      [x["ticker"] for x in ep.sort_rows(rows)] == ORDER
      and [x["ticker"] for x in ep.sort_rows(rows[::-1])] == ORDER)
check("[4c] the filter holds the four that are approaching or in the exit zone",
      sorted(x["ticker"] for x in ep.near_exit(rows)) == ["APP1", "APP2", "EXIT1", "EXIT2"])

# ======================================================================
print("\nPART 5: the grade follows TASK 113's per-company replace")
# ======================================================================
fresh_volume()
upload(workbook(["CSL.AX", "AAPL"], DCF, {"CSL.AX": "A", "AAPL": "B"}), "one.xlsx")
first = bcd.load_live_data()
upload(workbook(["AAPL"], {"AAPL": 210.0}, {"AAPL": "C"}), "two.xlsx")
second = bcd.load_live_data()
check("[5a] not in the second upload -> grade kept; re-uploaded -> replaced",
      grades_of(first) == {"CSL.AX": "A", "AAPL": "B"} and grades_of(second) == {"CSL.AX": "A", "AAPL": "C"})
check("[5b] each company keeps its own DCF, file and date",
      (bcd.exit_inputs(second, "CSL.AX")["source_file"], bcd.exit_inputs(second, "CSL.AX")["dcf"],
       bcd.exit_inputs(second, "AAPL")["source_file"], bcd.exit_inputs(second, "AAPL")["dcf"])
      == ("one.xlsx", 100.0, "two.xlsx", 210.0))
upload(workbook(["AAPL"], {"AAPL": 210.0}), "three.xlsx")
third = bcd.load_live_data()
check("[5c] re-uploaded from a workbook without the column -> that company's grade is cleared, "
      "the other's kept", grades_of(third) == {"CSL.AX": "A"})
removed = bcd.remove_company("CSL.AX")
check("[5d] removing a company takes its grade; restoring brings it back",
      not grades_of(bcd.load_live_data())
      and grades_of(bcd.restore_companies(removed["entry"]["archive_path"], ["CSL.AX"])["data"])
      == {"CSL.AX": "A"})
no_col_a, no_col_b = build(workbook(["CSL.AX", "AAPL"], DCF)), build(workbook(["AAPL"], {"AAPL": 210.0}))
merged = bcd.merge_per_ticker_rebuild(no_col_a, no_col_b, "f", "2026-12-25T00:00:00+00:00", "u")
check("[5e] workbooks without the column: the merged data has only the keys it had before",
      set(merged) == {"generated_at", "tickers", "sections", "build_warnings", "company_meta"})
base = subprocess.run(["git", "show", "8a5573ab000e0e97c02b5f773bef076d0aa39167:build_compounder_data.py"],
                      cwd=REPO_ROOT, capture_output=True, text=True)
if base.returncode == 0:
    import types
    old_bcd = types.ModuleType("old_bcd")
    old_bcd.__file__ = bcd.__file__
    exec(compile(base.stdout, "old_bcd", "exec"), old_bcd.__dict__)
    book_a, book_b = workbook(["CSL.AX", "AAPL"], DCF), workbook(["AAPL"], {"AAPL": 210.0})
    old_a, old_b = (json.loads(json.dumps(old_bcd.build(io.BytesIO(b)))) for b in (book_a, book_b))
    old_merged = old_bcd.merge_per_ticker_rebuild(old_a, old_b, "f", "2026-12-25T00:00:00+00:00", "u")
    check("[5f] ...and is identical to what the code before this task produced",
          same_but(old_merged) == same_but(merged) and "owner_only" not in merged)

# ======================================================================
print("\nPART 6: absent from every public path")
# ======================================================================
import research_snapshot_render as rsr

GRADED = json.loads(json.dumps(LAST))
GRADED["company_meta"] = {t: {"source_file": "f.xlsx", "uploaded_at": days_ago(1)} for t in T}
REGRADED = copy.deepcopy(GRADED)
REGRADED["owner_only"]["exit_grade"] = {"CSL.AX": "ZZGRADEZZ", "AAPL": "ZZGRADEZZ"}
UNGRADED = {k: v for k, v in GRADED.items() if k != "owner_only"}


def public_outputs(data):
    cp = data["sections"]["Company Potential"]
    out = {"slug_map": rsr.slug_map(data), "list": rsr.list_public_research(data)}
    for t in T:
        for lang in ("en", "es"):
            out[f"sections {t} {lang}"] = rsr.public_sections_data(t, data, lang)
            out[f"potential {t} {lang}"] = rsr._company_potential_html(cp, t, lang)
            out[f"page {t} {lang}"] = rsr.render_research_snapshot(t, data, "https://x.test", lang)
    return {k: json.dumps(v, sort_keys=True) for k, v in out.items()}


for gate in (False, True):
    with mock.patch.object(rsr, "_PAYWALL_ENABLED", gate):
        a, b, c = (public_outputs(d) for d in (GRADED, REGRADED, UNGRADED))
        joined = "".join(a.values()) + "".join(b.values())
        check(f"[6a] paywall {'on' if gate else 'off'}: slug map, research list, API sections, Company "
              "Potential and /s/research page identical with, without and with different grades", a == b == c)
        check(f"[6b] ...and nothing in them mentions it (paywall {'on' if gate else 'off'})",
              not any(x in joined for x in ("owner_only", "exit_grade", "Exit grade", "ZZGRADEZZ")))
check("[6c] (the outputs compared really hold the research text)",
      "CSL.AX" in a["list"] and all(len(v) > 500 for k, v in public_outputs(GRADED).items()
                                    if k.startswith(("page", "potential"))))

prompts = []
os.environ["ANTHROPIC_API_KEY"] = "test"
with mock.patch.object(bcd, "_cp_load_corrections_cache", lambda: {}), \
        mock.patch.object(bcd, "_cp_save_corrections_cache", lambda cache: None), \
        mock.patch.object(bcd, "_cp_correct_batch_via_ai",
                       side_effect=lambda items, *a, **k: prompts.append(copy.deepcopy(items)) or {}):
    build(workbook(T, DCF, GRADES))
    graded_prompts, prompts = prompts, []
    build(workbook(T, DCF))
os.environ.pop("ANTHROPIC_API_KEY")
check("[6d] the AI grammar check gets exactly the same text with and without the grade column",
      graded_prompts and graded_prompts == prompts
      and "Exit grade" not in json.dumps(graded_prompts))

import data_export_engine

wb_out = data_export_engine.build_deep_dive_workbook("CSL.AX", {}, GRADED["sections"])
cells = [str(c.value) for ws in openpyxl.load_workbook(io.BytesIO(wb_out)) for row in ws.iter_rows()
         for c in row if c.value is not None]
check("[6e] the Excel export has no trace of it",
      len(cells) > 20 and not any("xit grade" in c or "owner_only" in c for c in cells))
check("[6f] the admin data download leaves the private key out, and only that",
      bcd.without_owner_only(GRADED) == UNGRADED)


def grep(*patterns):
    args = [x for p in patterns for x in ("-e", p)]
    return set(subprocess.run(["git", "grep", "--untracked", "-lE", *args, "--", "*.py", ":!tests/"],
                              cwd=REPO_ROOT, capture_output=True, text=True).stdout.split())


check("[6g] one module knows the private key exists: build_compounder_data.py",
      grep(r"[\"']owner_only[\"']", r"[\"']exit_grade[\"']") == {"build_compounder_data.py"})
check("[6h] only app.py's Research page reads it, and only app.py/compounder_ui.py/"
      "build_compounder_data.py use the maths",
      grep(r"exit_inputs\(") == {"build_compounder_data.py", "app.py"}
      and grep(r"import exit_points") == {"build_compounder_data.py", "app.py", "compounder_ui.py"})
app_src = open(os.path.join(REPO_ROOT, "app.py"), encoding="utf-8").read()
check("[6i] the only download of the raw dataset is the filtered one",
      "json.dumps(new_data" not in app_src and "without_owner_only(new_data)" in app_src)

# ======================================================================
print("\nPART 7: the real pages, owner and everyone else")
# ======================================================================
from streamlit.testing.v1 import AppTest
import ai_gate

OWNER = ai_gate.owner_email()
PRICES = {"CSL.AX": 250.0, "AAPL": 280.0, "BP.L": 1.0, "NOTE.AX": 5.0}
# CSL.AX A: exit 200, price 250 -> Exit zone.  AAPL B: exit 300, 280 -> Approaching.
# BP.L C: exit 4, 1 -> Far.                    NOTE.AX: no grade.

SCRIPT = f"""
import sys
sys.path.insert(0, {REPO_ROOT!r})
import streamlit as st
import app
app._load_compounder_data.clear()
app.page_research()
"""
MARKS = [i18n.t(k, lang) for lang in ("en", "es") for k in
         ("exit.watchlist_title", "exit.watchlist_caption", "exit.guide", "exit.tile.price_vs_dcf")]


def research(email, ticker=None, lang="en", session=None, prices=PRICES):
    """(AppTest, page text, tickers whose live price was fetched)."""
    fetched = []

    def price(t):
        fetched.append(t)
        return prices.get(t)

    at = AppTest.from_string(SCRIPT, default_timeout=100)
    at.session_state["lang"] = lang
    for k, v in (session or {}).items():
        at.session_state[k] = v
    if ticker:
        at.query_params["ticker"] = ticker
    # Importing app.py renders the default Home page as well; its own
    # price lookups aren't this page's.
    import app
    real_rows = app._exit_rows
    with mock.patch("paywall_engine.current_user_email", lambda: email), \
            mock.patch.object(app, "_exit_rows", side_effect=real_rows) as calls, \
            mock.patch.object(app.fundamentals_data, "get_live_price", price):
        at.run()
    return at, "\n".join(str(e.value) for e in list(at.markdown) + list(at.caption)), calls.call_count


fresh_volume()
upload(workbook(T, DCF, GRADES), "smsf <2026>.xlsx")
at, page, n = research(OWNER)
check("[7a] owner: the company picker runs, watchlist on top with its caption",
      not at.exception and "#### Exit watchlist" in page
      and "only you can see this · prices from last night's scan" in page
      and page.index("Exit watchlist") < page.index(i18n.t("research.shelf_title", "en")))
table = next(m.value for m in at.markdown if "<table" in m.value and "Rise to exit" in m.value)
check("[7b] rows sorted: exit zone, approaching, far, set grade",
      sorted(T, key=table.index) == ["CSL.AX", "AAPL", "BP.L", "NOTE.AX"])
check("[7c] a row's values: grade with multiple, DCF, exit, live price, rise (300/280 - 1 = 7.1%), status",
      all(x in table for x in ("B · 1.5×", "$200.00", "$300.00", "$280.00", "+7.1%", ">Approaching<",
                               "A · 2.0×", "-20.0%", ">Exit zone<")))
check("[7d] AUD, USD and GBP each in their own symbol",
      "$250.00" in table and "$280.00" in table and "£4.00" in table and "£1.00" in table
      and [currency_format.format_money(1234.5, t, decimals=2) for t in ("CSL.AX", "AAPL", "BP.L")]
      == ["$1,234.50", "$1,234.50", "£1,234.50"])
chips = next(b for b in at.get("button_group") if b.key == "exit_watchlist_filter")
check("[7e] chips count 4 and 2", [str(o.content) for o in chips.proto.options]
      == ["All (4)", "Approaching + exit zone (2)"])
at2, page2, _ = research(OWNER, session={"exit_watchlist_filter": "near"})
table2 = next(m.value for m in at2.markdown if "<table" in m.value and "Rise to exit" in m.value)
check("[7f] the filter leaves just those two",
      not at2.exception and [t in table2 for t in T] == [True, True, False, False])

at, page, n = research(OWNER, "AAPL")
box = next((m.value for m in at.markdown if "Exit = DCF × multiple" in m.value), "")
check("[7g] owner, company page: the box, its headline, tiles and guide",
      not at.exception and n == 1 and all(x in box for x in (
          "Exit $300.00 · B (good) 1.5× DCF", ">Approaching<", "$200.00", "1.40×", "+7.1%", "$270.00",
          "Far &lt;90%", "Exit zone ≥ exit: consider trimming")))
check("[7h] ...with that company's own upload date and file name, escaped",
      "smsf &lt;2026&gt;.xlsx" in box and i18n.format_date_dmy(datetime.now(timezone.utc)) in box)
values = [m.value for m in at.markdown]
check("[7i] ...below the section's heading; no watchlist on this page",
      values.index("### AAPL - Fair Value") < values.index(box) and "Exit watchlist" not in page)
box_none = next(m.value for m in research(OWNER, "NOTE.AX")[0].markdown if "Exit = DCF" in m.value)
check("[7j] no grade: the guide still shows, with 'set a grade' and no exit price",
      "set a grade to see an exit price" in box_none and "Exit $" not in box_none)
at, _, _ = research(OWNER, "AAPL", prices={})
box_np = next(m.value for m in at.markdown if "Exit = DCF" in m.value)
check("[7k] no live price: says so, nothing invented, no crash",
      not at.exception and ">No price<" in box_np and "+7.1%" not in box_np)
at, es_page, _ = research(OWNER, "AAPL", lang="es")
at_w, es_shelf, _ = research(OWNER, lang="es")
check("[7l] Spanish",
      not at.exception and not at_w.exception and i18n.t("exit.guide", "es").split("<")[0] in es_page
      and "Salida $300.00 · B (buena) 1.5× DCF" in es_page and "Lista de salida" in es_shelf
      and "solo tú puedes ver esto" in es_shelf)
check("[7m] every exit.* string exists in both languages, with the same placeholders",
      {k for k in i18n.EN if k.startswith("exit.")} == {k for k in i18n.ES if k.startswith("exit.")}
      and all(sorted(__import__("re").findall(r"{(\w+)}", i18n.EN[k]))
              == sorted(__import__("re").findall(r"{(\w+)}", i18n.ES[k]))
              for k in i18n.EN if k.startswith("exit.")))

# Everyone else, with every switch that opens anything on this site on.
SWITCHES = sorted(set(subprocess.run(
    ["git", "grep", "-ohE", r"[\"'][A-Z0-9_]+_(LIVE|ENABLED)[\"']", "--", "*.py", ":!tests/"],
    cwd=REPO_ROOT, capture_output=True, text=True).stdout.replace('"', "").replace("'", "").split())
    - {"PAYWALL_ENABLED", "SIGNIN_WALL_LIVE", "SCHEDULER_ENABLED"})
for who, email in (("signed-out visitor", None), ("another signed-in user", "someone@example.com")):
    for desc, env, session in (
            ("default", {}, {}),
            (f"all {len(SWITCHES)} feature switches on", {s: "1" for s in SWITCHES}, {}),
            ("admin view unlocked", {"ADMIN_REFRESH_KEY": "k"}, {"full_view_unlocked": True})):
        with mock.patch.dict(os.environ, env):
            for ticker in (None, "AAPL"):
                at, page, n = research(email, ticker, session=session)
                reached = ("### AAPL - Fair Value" if ticker else i18n.t("research.shelf_title", "en")) in page
                check(f"[7n] {who}, {desc}, {'company page' if ticker else 'picker'}: page renders, no exit "
                      "points, no price fetched", not at.exception and reached and n == 0
                      and not any(m in page for m in MARKS)
                      and not any(b.key == "exit_watchlist_filter" for b in at.get("button_group")))

import compounder_ui


def rendered(fn, email):
    """Everything `fn` sends to st.markdown/caption/pills when called directly."""
    out = []
    email_fn = email if callable(email) else (lambda: email)
    with mock.patch("paywall_engine.current_user_email", email_fn), \
            mock.patch.object(compounder_ui, "st") as st_mock:
        st_mock.markdown.side_effect = st_mock.caption.side_effect = lambda x, **k: out.append(x)
        st_mock.pills.return_value = "all"
        st_mock.tabs.side_effect = lambda labels, **k: [mock.MagicMock() for _ in labels]
        fn()
    return "\n".join(out)


def broken_email():
    raise RuntimeError("auth is down")


INFO = {**ep.evaluate("B", 200.0, 280.0, UP, NOW), "ticker": "AAPL", "name": None,
        "uploaded_at": UP, "source_file": "f.xlsx", "archived_label": None}
box_fn = lambda: compounder_ui.render_exit_box(INFO, "AAPL")
list_fn = lambda: compounder_ui.render_exit_watchlist([INFO])
check("[7o] both renderers check the owner themselves, and fail closed",
      all(rendered(f, OWNER) for f in (box_fn, list_fn))
      and not any(rendered(f, who) for f in (box_fn, list_fn)
                  for who in (None, "", "someone@example.com", broken_email)))

FV = {"Fair Value": GRADED["sections"]["Fair Value"]}
section = lambda **k: rendered(lambda: compounder_ui.render_section(FV, "AAPL", "Fair Value", **k), OWNER)
check("[7p] Deep Dive (is_auto=True, and by default): no box even for the owner with exit data passed in",
      "Exit = DCF" in section(is_auto=False, exit_info=INFO)
      and "Exit = DCF" not in section(is_auto=True, exit_info=INFO)
      and "Exit = DCF" not in section(exit_info=INFO))
check("[7q] a caller that passes no exit_info gets what it always got",
      section(is_auto=False) == section(is_auto=True)
      and section(is_auto=False, exit_info=INFO).endswith(section(is_auto=False).split("\n", 1)[1]))
with mock.patch.object(compounder_ui, "render_news_tab"), \
        mock.patch.object(compounder_ui, "render_trading_cost_tab"):
    tabs = rendered(lambda: compounder_ui.render_tabs(
        {**FV, "owner_only": GRADED["owner_only"], "exit_info": INFO}, "AAPL", ["Fair Value"], "k"), OWNER)
check("[7r] render_tabs() (the Deep Dive route) with exit data lying in its input: no box",
      tabs and "Exit = DCF" not in tabs)

# ======================================================================
print("\nPART 8: an archived snapshot uses its own values")
# ======================================================================
fresh_volume()
upload(workbook(["AAPL"], {"AAPL": 100.0}, {"AAPL": "A"}), "old.xlsx")
upload(workbook(["AAPL"], {"AAPL": 200.0}, {"AAPL": "B"}), "new.xlsx")
label = f"Archived - {bcd.list_archived_snapshots()[0]['label']}"
for ticker, find in (("AAPL", "Exit = DCF"), (None, "<table")):
    live_at, live_page, _ = research(OWNER, ticker)
    old_at, old_page, _ = research(OWNER, ticker, session={"cp_snapshot_pick": label})
    live_html = next(m.value for m in live_at.markdown if find in m.value)
    old_html = next(m.value for m in old_at.markdown if find in m.value)
    where = "box" if ticker else "watchlist"
    # live: 200 x 1.5 = 300; archived: 100 x 2.0 = 200, which 280 is past.
    check(f"[8a] {where}: live shows B/200/300, the archive A/100/200",
          not live_at.exception and not old_at.exception
          and all(x in live_html for x in ("$200.00", "$300.00", ">Approaching<"))
          and all(x in old_html for x in ("$100.00", "$200.00", ">Exit zone<"))
          and "$300.00" not in old_html)
    check(f"[8b] {where}: only the archive is labelled archived",
          "Archived snapshot (" in old_page and "Archived snapshot (" not in live_page)
    if ticker:
        check("[8c] box: the archive shows its own file name",
              "old.xlsx" in old_html and "new.xlsx" not in old_html)

# ======================================================================
print("\nPART 9: no scoring/ranking engine file was touched")
# ======================================================================
BASE = "8a5573ab000e0e97c02b5f773bef076d0aa39167"
ENGINES = ["top100_engine.py", "support_levels_engine.py", "drop_chip_engine.py",
           "rising_stars_engine.py", "temp_setback_engine.py", "commodities_engine.py",
           "industries_engine.py", "scheduler_engine.py"]


def git(*args):
    return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True)


# Up to the commit that added this file, so later tasks may edit them.
added_in = git("log", "--diff-filter=A", "--format=%H", "--",
               "tests/" + os.path.basename(__file__)).stdout.split()
engine_diff = git("diff", "--name-only", BASE, *added_in[-1:], "--", *ENGINES, "research_snapshot_render.py")
check("[9a] empty diff against 8a5573a on all 8 engine files and research_snapshot_render.py",
      engine_diff.returncode == 0 and engine_diff.stdout == ""
      and all(os.path.exists(os.path.join(REPO_ROOT, f)) for f in ENGINES))

# ======================================================================
print("\nPART 10: nightly-scan price (Director fix 25 Dec 2026), live fallback, scale")
# ======================================================================
import app
import snapshot_store as ss

fresh_volume()
_T10 = ["SCANNED.AX", "UNSCANNED.AX"]
_D10 = {"SCANNED.AX": 100.0, "UNSCANNED.AX": 100.0}
_G10 = {"SCANNED.AX": "A", "UNSCANNED.AX": "A"}
data10 = build(workbook(_T10, _D10, _G10))
ss.save_snapshot("SCANNED.AX", "ASX200", {"Price": 150.0})
# UNSCANNED.AX deliberately never saved -> snapshot_store.get_snapshot()
# returns None for it.

_live_calls = []


def _fake_live_price(ticker):
    _live_calls.append(ticker)
    return 999.0  # a value the nightly price must never be confused with


with mock.patch.object(app.fundamentals_data, "get_live_price", _fake_live_price):
    rows10 = {r["ticker"]: r for r in app._exit_rows(_T10, data10)}

check(f"[10a] nightly price used when present - got {rows10['SCANNED.AX']['price']}",
      rows10["SCANNED.AX"]["price"] == 150.0 and rows10["SCANNED.AX"]["price_is_live"] is False)
check("[10b] live fallback only for the unscanned ticker, marked live",
      rows10["UNSCANNED.AX"]["price"] == 999.0 and rows10["UNSCANNED.AX"]["price_is_live"] is True
      and _live_calls == ["UNSCANNED.AX"])

# 200 companies, all but 3 already scanned -> at most 3 live calls.
_T10b = [f"SC{i}.AX" for i in range(197)] + ["UX0.AX", "UX1.AX", "UX2.AX"]
_D10b = {t: 100.0 for t in _T10b}
_G10b = {t: "A" for t in _T10b}
data10b = build(workbook(_T10b, _D10b, _G10b))
for t in _T10b:
    if not t.startswith("UX"):
        ss.save_snapshot(t, "ASX200", {"Price": 150.0})
_live_calls.clear()
with mock.patch.object(app.fundamentals_data, "get_live_price", _fake_live_price):
    rows10b = {r["ticker"]: r for r in app._exit_rows(_T10b, data10b)}
check(f"[10c] 200 companies, 197 already scanned -> no live calls for the scanned ones, exactly "
      f"3 for the unscanned - got {sorted(_live_calls)}",
      sorted(_live_calls) == ["UX0.AX", "UX1.AX", "UX2.AX"]
      and all(not rows10b[t]["price_is_live"] for t in _T10b if not t.startswith("UX")))

# .L fixture: DCF and workbook price (column H) typed in PENCE; the
# fetched price (nightly or live) comes back in POUNDS - a ~100x
# mismatch the guard must correct (only the fetched price, never the
# workbook's own DCF/price figures).
_T10c = ["PENCE.L"]
data10c = build(workbook(_T10c, {"PENCE.L": 165.0}, {"PENCE.L": "A"}))  # DCF = 165p
data10c["sections"]["Fair Value"]["valuation_methods"]["PENCE.L"]["price"] = 110.0  # workbook price = 110p
ss.save_snapshot("PENCE.L", "FTSE", {"Price": 1.70})  # fetched price = GBP 1.70 (~170p)
rows10c = {r["ticker"]: r for r in app._exit_rows(_T10c, data10c)}
# ratio = 1.70 / 110.0 = 0.0155, in [0.005, 0.02] -> x100 -> 170.0.
# exit = 165 * 2.0 (A) = 330; 170 is Far (< approach_price 0.9*330=297).
check(f"[10d] .L fixture: price converted pence<->pounds and the exit status is correct on the "
      f"converted figure - got price={rows10c['PENCE.L']['price']}, "
      f"unit={rows10c['PENCE.L']['price_unit']}, status={rows10c['PENCE.L']['status']}",
      near(rows10c["PENCE.L"]["price"], 170.0) and rows10c["PENCE.L"]["price_unit"] == "mul100"
      and rows10c["PENCE.L"]["status"] == ep.FAR)

# AUD/USD fixture: ordinary same-unit ratio (no GBp-style mismatch) ->
# no conversion at all.
_T10d = ["OZCO.AX"]
data10d = build(workbook(_T10d, {"OZCO.AX": 80.0}, {"OZCO.AX": "A"}))
data10d["sections"]["Fair Value"]["valuation_methods"]["OZCO.AX"]["price"] = 75.0
ss.save_snapshot("OZCO.AX", "ASX200", {"Price": 90.0})
rows10d = {r["ticker"]: r for r in app._exit_rows(_T10d, data10d)}
check(f"[10e] AUD/USD-style fixture (ordinary ratio, no pence/pounds mismatch) -> price unchanged, "
      f"unit native - got price={rows10d['OZCO.AX']['price']}, unit={rows10d['OZCO.AX']['price_unit']}",
      near(rows10d["OZCO.AX"]["price"], 90.0) and rows10d["OZCO.AX"]["price_unit"] == "native")

# Direct unit tests of the pure guard itself.
check("[10f] normalize_price_unit: ratio 100 (pence vs pounds) -> div100",
      ep.normalize_price_unit(165.0, 1.65) == (1.65, "div100"))
check("[10g] normalize_price_unit: ratio 0.01 (pounds vs pence) -> mul100",
      ep.normalize_price_unit(1.65, 165.0) == (165.0, "mul100"))
check("[10h] normalize_price_unit: ordinary ratio near 1 -> native, unchanged",
      ep.normalize_price_unit(100.0, 95.0) == (100.0, "native"))
check("[10i] normalize_price_unit: missing workbook_price -> native, unchanged",
      ep.normalize_price_unit(100.0, None) == (100.0, "native"))

print(f"\nTASK 112 RESULTS: {passed} passed, {failed} failed")
if failed:
    print("SOME TASK 112 FIXTURES FAILED")
    sys.exit(1)
print("ALL TASK 112 FIXTURES PASSED")
