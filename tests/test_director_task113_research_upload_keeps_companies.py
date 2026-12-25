"""
TASK 113 (Director-directed, 25 Dec 2026) - a Research workbook upload
must NEVER delete a company. Uploading used to replace the whole of
compounder_data.json, so any company not in the uploaded workbook
vanished from the site. Now each company in the upload is replaced
outright and every other company is left exactly as it was.

Most checks run real .xlsx fixtures through the real
build_compounder_data.build(), so they cover whatever per-company
structures build() produces, not a hand-kept list of them. The workbooks
are synthetic; the only thing stubbed is the Yahoo bundle lookup.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task113_research_upload_keeps_companies.py
"""
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

TESTVOL = tempfile.mkdtemp(prefix="task113_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL
os.environ.pop("ANTHROPIC_API_KEY", None)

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


def raises(fn):
    try:
        fn()
    except bcd.ResearchDataError:
        return True
    return False


import openpyxl
from openpyxl.comments import Comment
from openpyxl.utils import column_index_from_string as col_idx, get_column_letter

import build_compounder_data as bcd
import volume_monitor

bcd.fundamentals_data.get_bundle = lambda ticker: None


def fresh_volume():
    vol = tempfile.mkdtemp(prefix="vol_", dir=TESTVOL)
    os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = vol
    return vol


# ----------------------------------------------------------------------
# Workbook fixture: every sheet build() reads, every column it reads
# filled, so every per-company structure comes out non-empty.
# ----------------------------------------------------------------------
MARGIN, ONLY_IN_A, CLEARED = "Fixture Margin", "Column Only In A", "Fixture Cleared"


def workbook(tickers, base, margin_col="J", extra=None, cleared=(), assumption=0.04):
    """`base` offsets every number, so two workbooks never share a value.
    `extra`: {column letter: header} further commented Stock Analysis columns."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    periods = ["TTM"] + [str(y) for y in range(2025, 2015, -1)]
    for sheet in bcd.TICKER_COL:
        ws = wb.create_sheet(sheet)
        tcol = bcd.TICKER_COL[sheet]
        for c in range(1, 125):
            if c == tcol:
                ws.cell(row=3, column=c, value="Ticker")
                continue
            ws.cell(row=2, column=c, value=periods[c % 11])
            ws.cell(row=3, column=c, value=f"{sheet} col {get_column_letter(c)}")
        for i, t in enumerate(tickers):
            for c in range(1, 125):
                ws.cell(row=4 + i, column=c,
                        value=t if c == tcol else float(base + i * 1000 + c))
    sa = wb["Stock Analysis"]
    for i, t in enumerate(tickers):
        sa.cell(row=4 + i, column=5, value=f"Industry {base}")
        sa.cell(row=4 + i, column=6, value=f"CEO {base}")
    sa["BU2"] = "Share Price Growth"
    for n, c in enumerate(range(col_idx("BU"), col_idx("CD"))):
        sa.cell(row=3, column=c, value=str(2026 - n))
    sa["CD3"] = "10y Average"
    commented = {margin_col: MARGIN, **(extra or {})}
    for letter, header in commented.items():
        sa[f"{letter}3"] = header
        sa[f"{letter}3"].comment = Comment(f"What {header} means", "Andrew")
        for i in range(len(tickers)):
            sa[f"{letter}{4 + i}"] = (
                None if (tickers[i], header) in cleared
                else base + i * 1000 + (0.5 if header == MARGIN else 0.25))
    iv = wb["IV2BV"]
    for start, header in (("I", "Free Cash Flow"), ("AE", "Book Value Per Share")):
        for n in range(11):
            iv.cell(row=3, column=col_idx(start) + n, value=header)
            iv.cell(row=2, column=col_idx(start) + n, value=periods[n])
    coc = wb["Cost of Capital Analysis"]
    for ref in bcd.WACC_BUILDUP_ASSUMPTION_CELLS.values():
        coc[ref] = assumption
    cp = wb["Company Potential"]
    text_cols = ([(l, h) for l, h, _, _ in bcd.COMPANY_POTENTIAL_HML]
                 + [(l, h) for l, h, _ in bcd.COMPANY_POTENTIAL_YESNO]
                 + [(l, h) for _, cols in bcd.COMPANY_POTENTIAL_TEXT_GROUPS for l, h, _ in cols])
    for letter, header in text_cols:
        cp[f"{letter}3"] = header
        for i, t in enumerate(tickers):
            cp[f"{letter}{4 + i}"] = f"{t} {letter} text {base}"
    cp["BV3"].comment = Comment("The verdict", "Andrew")
    pc = wb.create_sheet("Price Calc")
    for c in range(2, 123):
        pc.cell(row=2, column=c, value=f"20{c // 12 + 16:02d}-{c % 12 + 1:02d}-01")
        for i in range(len(tickers)):
            pc.cell(row=3 + i, column=c, value=float(base + i * 1000 + c))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build(book):
    return bcd.build(io.BytesIO(book))


def upload(book, name):
    return bcd.apply_rebuild(build(book), name, book)


def live():
    return bcd.load_live_data()


def metric(data, label, section="Fundamentals"):
    return next((m for m in data["sections"][section]["metrics"] if m["label"] == label), None)


def ticker_maps(data):
    """Independent of the code under test: every {ticker: ...} dict under
    a section, found by content."""
    known = set(data["tickers"])
    return {(s, k): v for s, sec in data["sections"].items() for k, v in sec.items()
            if isinstance(v, dict) and set(v) & known}


BOOK_A = workbook(["X.AX", "Y"], 100, extra={"K": ONLY_IN_A, "L": CLEARED})
BOOK_B = workbook(["X.AX"], 50000, margin_col="M", extra={"L": CLEARED},
                  cleared={("X.AX", CLEARED)}, assumption=0.09)

# ======================================================================
# PART 1: upload A {X, Y}, then B {X}: Y untouched, X entirely B's.
# ======================================================================
print("PART 1: a company not in the upload is untouched; one in it is fully replaced")
fresh_volume()
res_a = upload(BOOK_A, "book_a.xlsx")
after_a = live()
res_b = upload(BOOK_B, "book_b.xlsx")
after_b = live()
fresh_b = json.loads(json.dumps(build(BOOK_B)))

check("[1a] Y is still there after B", set(after_b["tickers"]) == {"X.AX", "Y"})
maps_a, maps_b = ticker_maps(after_a), ticker_maps(after_b)
expected_maps = {
    "price_history", "share_price_growth", "iv_bv_bar", "iv_bv_series", "iv_bv_vs_price",
    "fcf_growth", "book_value_growth", "series", "pe_ratio_refs", "valuation_methods",
    "valuation_inputs", "wacc_roic_series", "wacc_buildup", "hml_ratings", "yesno_checks",
    "text_groups", "value_created"}
check("[1b] the fixture really fills all 17 per-company maps (so nothing below passes vacuously)",
      {k for _, k in maps_a} == expected_maps and all("Y" in v for v in maps_a.values()))
check("[1c] Y: tickers entry byte-identical",
      json.dumps(after_a["tickers"]["Y"]) == json.dumps(after_b["tickers"]["Y"]))
for key, v in sorted(maps_a.items()):
    check(f"[1d] Y: {key[0]}/{key[1]} byte-identical",
          json.dumps(v["Y"]) == json.dumps(maps_b[key].get("Y")))


def y_metrics(data):
    return {(s, m["label"]): json.dumps(m["values"]["Y"])
            for s, sec in data["sections"].items() for m in sec["metrics"] if "Y" in m["values"]}


check("[1e] Y: every metric in every section byte-identical, none lost",
      len(y_metrics(after_a)) > 20 and y_metrics(after_a) == y_metrics(after_b))
check("[1f] company_records() agrees Y is identical",
      bcd.company_records(after_a, "Y") == bcd.company_records(after_b, "Y"))
meta_free = {k: v for k, v in after_b.items() if k != "company_meta"}
check("[1g] X holds exactly what workbook B alone says about it - nothing more, nothing less",
      bcd.company_records(meta_free, "X.AX") == bcd.company_records(fresh_b, "X.AX")
      and bcd.company_records(after_a, "X.AX") != bcd.company_records(after_b, "X.AX"))
check("[1h] a column B's workbook doesn't have: gone for X, kept for Y",
      "X.AX" in metric(after_a, ONLY_IN_A)["values"]
      and set(metric(after_b, ONLY_IN_A)["values"]) == {"Y"})
check("[1i] neither input is modified by the merge",
      (lambda o, f: (bcd.merge_per_ticker_rebuild(o, f), o == after_a and f == fresh_b)[1])(
          copy.deepcopy(after_a), copy.deepcopy(fresh_b)))
check("[1j] first-ever upload (no prior data): exactly the built workbook",
      {k: v for k, v in after_a.items() if k not in ("company_meta", "generated_at")}
      == {k: v for k, v in json.loads(json.dumps(build(BOOK_A))).items() if k != "generated_at"})

# A field for X present in A and simply absent in B.
f2 = copy.deepcopy(fresh_b)
del f2["sections"]["Value vs Book"]["fcf_growth"]["X.AX"]
m2 = bcd.merge_per_ticker_rebuild(after_a, f2)
check("[1k] X has no FCF growth in the new upload -> no stale entry, Y's still there",
      set(m2["sections"]["Value vs Book"]["fcf_growth"]) == {"Y"})
f3 = copy.deepcopy(fresh_b)
del f3["sections"]["Fair Value"]
m3 = bcd.merge_per_ticker_rebuild(after_a, f3)
check("[1l] a whole section missing from the new build keeps Y's data and drops X's",
      set(m3["sections"]["Fair Value"]["valuation_methods"]) == {"Y"})

# Structures build() doesn't produce today.
old_future, new_future = copy.deepcopy(after_a), copy.deepcopy(fresh_b)
old_future["sections"]["Fundamentals"].update(
    future_map={"X.AX": 1, "Y": 2}, nested={"group": {"X.AX": 1, "Y": 2}, "note": "old"})
old_future["future_top"] = {"X.AX": "old", "Y": "keep"}
new_future["sections"]["Fundamentals"].update(
    future_map={"X.AX": 9}, nested={"group": {"X.AX": 9}, "note": "new"})
new_future["future_top"] = {"X.AX": "new"}
m4 = bcd.merge_per_ticker_rebuild(old_future, new_future)
check("[1m] per-company maps added to build() later merge correctly with no code change",
      m4["sections"]["Fundamentals"]["future_map"] == {"X.AX": 9, "Y": 2}
      and m4["sections"]["Fundamentals"]["nested"] == {"group": {"X.AX": 9, "Y": 2}, "note": "new"}
      and m4["future_top"] == {"X.AX": "new", "Y": "keep"})

# ======================================================================
print("\nPART 2: a deliberately cleared cell stays cleared (audit fix 2.11)")
# ======================================================================
cleared = metric(after_b, CLEARED)
check("[2a] X had a value in A, blank in B -> blank now",
      metric(after_a, CLEARED)["values"]["X.AX"] is not None
      and cleared["values"]["X.AX"] is None)
check("[2b] Y keeps its own value in that same column",
      cleared["values"]["Y"] == metric(after_a, CLEARED)["values"]["Y"] is not None)

# ======================================================================
print("\nPART 3: columns are matched by header label, not by letter")
# ======================================================================
moved = [m for m in after_b["sections"]["Fundamentals"]["metrics"] if m["label"] == MARGIN]
check("[3a] a column that moved J -> M is one metric, tagged with its new letter",
      metric(after_a, MARGIN)["key"] == "J" and len(moved) == 1 and moved[0]["key"] == "M")
check("[3b] ...holding X's new value and Y's old one",
      moved[0]["values"] == {"X.AX": 50000.5, "Y": metric(after_a, MARGIN)["values"]["Y"]})


def sec(*metrics):
    return {"tickers": {t: {} for m in metrics for t in m["values"]},
            "sections": {"S": {"sheet": "s", "metrics": list(metrics)}}}


def met(key, label, values, comment="c"):
    return {"key": key, "label": label, "comment": comment, "format": "num",
            "thresholds": None, "values": values}


same_letter = bcd.merge_per_ticker_rebuild(
    sec(met("J", "Old", {"X": 1, "Y": 2})), sec(met("J", "New", {"X": 3})))
check("[3c] same letter, different header -> two separate metrics, never mixed",
      [(m["label"], m["values"]) for m in same_letter["sections"]["S"]["metrics"]]
      == [("New", {"X": 3}), ("Old", {"Y": 2})])
dup = bcd.merge_per_ticker_rebuild(
    sec(met("C", "Twin", {"X": 1, "Y": 2}), met("D", "Twin", {"X": 3, "Y": 4})),
    sec(met("D", "Twin", {"X": 5}), met("E", "Twin", {"X": 6})))
check("[3d] a header used by two columns: paired in sheet order, nothing overwritten",
      [m["values"] for m in dup["sections"]["S"]["metrics"]] == [{"X": 5, "Y": 2}, {"X": 6, "Y": 4}])
dup2 = bcd.merge_per_ticker_rebuild(
    sec(met("C", "Twin", {"X": 1, "Y": 2}), met("D", "Twin", {"X": 3, "Y": 4})),
    sec(met("Q", "Twin", {"X": 5})))
check("[3e] two columns became one: Y keeps both of its values, neither guessed into X's column",
      [m["values"] for m in dup2["sections"]["S"]["metrics"]] == [{"X": 5}, {"Y": 2}, {"Y": 4}])

# ======================================================================
print("\nPART 4: workbook-level values always follow the latest upload")
# ======================================================================
assume = after_b["sections"]["Cost of Capital"]["wacc_buildup_assumptions"]
check("[4a] wacc_buildup_assumptions took B's values though B left Y out",
      set(assume.values()) == {0.09}
      and set(after_a["sections"]["Cost of Capital"]["wacc_buildup_assumptions"].values()) == {0.04})
f5 = copy.deepcopy(fresh_b)
del f5["sections"]["Cost of Capital"]["wacc_buildup_assumptions"]
check("[4b] a build without that key leaves the old assumptions in place",
      set(bcd.merge_per_ticker_rebuild(after_a, f5)["sections"]["Cost of Capital"]
          ["wacc_buildup_assumptions"].values()) == {0.04})
check("[4c] generated_at and build_warnings are B's",
      after_b["generated_at"] > after_a["generated_at"]
      and after_b["build_warnings"] == fresh_b["build_warnings"])

# ======================================================================
print("\nPART 5: company_meta")
# ======================================================================
meta_a, meta_b = after_a["company_meta"], after_b["company_meta"]
check("[5a] X's entry names B, with B's upload id and time",
      meta_b["X.AX"] == {"source_file": "book_b.xlsx",
                         "uploaded_at": res_b["entry"]["uploaded_at"],
                         "upload_id": res_b["entry"]["upload_id"]})
check("[5b] Y's entry from A is untouched",
      meta_b["Y"] == meta_a["Y"] and meta_b["Y"]["source_file"] == "book_a.xlsx")
legacy = copy.deepcopy(after_a)
del legacy["company_meta"]
legacy_merged = bcd.merge_per_ticker_rebuild(
    legacy, fresh_b, source_file="b.xlsx", uploaded_at="2026-12-25T01:02:03+00:00", upload_id="u")
check("[5c] a company from before tracking gets the fallback text, never a date",
      bcd.company_last_updated_label(legacy_merged, "Y") == bcd.COMPANY_META_UNKNOWN
      and bcd.company_last_updated_label(legacy_merged, "X.AX") == "b.xlsx on 25 Dec 2026, 01:02 UTC")
check("[5d] missing or malformed entries never crash the label",
      all(bcd.company_last_updated_label(d, "Y") == bcd.COMPANY_META_UNKNOWN for d in (
          None, {}, {"company_meta": None}, {"company_meta": {"Y": None}},
          {"company_meta": {"Y": {"source_file": "f"}}},
          {"company_meta": {"Y": {"uploaded_at": "nonsense"}}})))

# ======================================================================
print("\nPART 6: upload history log")
# ======================================================================
log = bcd.list_upload_history()
check("[6a] two uploads -> two entries, newest first",
      [e["file_name"] for e in log] == ["book_b.xlsx", "book_a.xlsx"])
check("[6b] A: both added; B: X refreshed, one kept unchanged",
      (log[1]["added"], log[1]["refreshed"], log[1]["kept_unchanged"]) == (["X.AX", "Y"], [], 0)
      and (log[0]["added"], log[0]["refreshed"], log[0]["kept_unchanged"]) == ([], ["X.AX"], 1))
check("[6c] A had nothing to archive; B points at an archive of exactly A's data",
      log[1]["archive_path"] is None and bcd.load_snapshot(log[0]["archive_path"]) == after_a)
check("[6d] both original workbooks are kept, byte for byte, findable from their entries",
      open(log[1]["workbook_path"], "rb").read() == BOOK_A
      and open(log[0]["workbook_path"], "rb").read() == BOOK_B)
check("[6e] saved workbooks don't show up as data snapshots",
      len(bcd.list_archived_snapshots()) == 1)
vol6 = fresh_volume()
with open(os.path.join(vol6, bcd.UPLOAD_HISTORY_FILE), "w") as f:
    f.write("{broken")
bcd.append_upload_history_entry({"upload_id": "1"})
check("[6f] an unreadable log is set aside, not overwritten",
      bcd.list_upload_history() == [{"upload_id": "1"}]
      and any(".unreadable-" in n for n in os.listdir(vol6)))

# ======================================================================
print("\nPART 7: archiving is unconditional, and nothing is saved when a step fails")
# ======================================================================
app_src = open(os.path.join(REPO_ROOT, "app.py")).read()
check("[7a] the archive opt-out is gone from the admin panel", "cp_admin_archive" not in app_src)


def live_bytes():
    with open(bcd._live_data_path(), "rb") as fh:
        return fh.read()


fresh_volume()
upload(BOOK_A, "a.xlsx")
before = live_bytes()
with mock.patch.object(bcd, "archive_current_snapshot", return_value=None):
    check("[7b] archive fails -> upload, removal refused",
          raises(lambda: upload(BOOK_B, "b.xlsx")) and raises(lambda: bcd.remove_company("Y")))
check("[7c] ...and the live file is byte-identical", live_bytes() == before)
empty = json.loads(json.dumps(build(BOOK_A)))
empty["tickers"] = {}
check("[7d] a workbook with no companies in it is refused, live file untouched",
      raises(lambda: bcd.apply_rebuild(empty, "e.xlsx", b"")) and live_bytes() == before)
with mock.patch.object(bcd, "_merge_node", side_effect=lambda o, n, *a: copy.deepcopy(n)):
    check("[7e] the safety check stops a merge that would lose Y (simulated full replace)",
          raises(lambda: upload(BOOK_B, "b.xlsx")) and live_bytes() == before)
with mock.patch.object(bcd.os, "replace", side_effect=OSError("disk full")):
    try:
        bcd.write_live_data({})
        _disk_full = False
    except OSError:
        _disk_full = True
check("[7f] a write that fails partway leaves the live file intact, and no temp file",
      _disk_full and live_bytes() == before
      and not any(n.endswith(".tmp") for n in os.listdir(bcd._cp_data_dir())))
with open(bcd._live_data_path(), "w") as f:
    f.write('{"tickers": {"X.AX"')
check("[7g] a damaged live file is refused, never treated as 'no data yet'",
      raises(lambda: upload(BOOK_B, "b.xlsx"))
      and live_bytes() == b'{"tickers": {"X.AX"')

# ======================================================================
print("\nPART 8: only companies in the upload are announced")
# ======================================================================
check("[8a] A announces both as added", (res_a["added"], res_a["refreshed"]) == (["X.AX", "Y"], []))
check("[8b] B announces only X, as updated; Y is in neither list",
      (res_b["added"], res_b["refreshed"]) == ([], ["X.AX"]))
# (the real announce_rebuild() call from the admin panel is checked in PART 10)

# ======================================================================
print("\nPART 9: remove a company, restore it from an archive")
# ======================================================================
fresh_volume()
upload(BOOK_A, "a.xlsx")
full = live()
rem = bcd.remove_company("X.AX")
removed = live()
check("[9a] X is gone from every structure",
      bcd.company_records(removed, "X.AX") == [] and '"X.AX"' not in json.dumps(
          {k: v for k, v in removed.items() if k != "build_warnings"}))
check("[9b] Y is untouched", bcd.company_records(full, "Y") == bcd.company_records(removed, "Y"))
check("[9c] the data was archived first, X included",
      bcd.load_snapshot(rem["entry"]["archive_path"]) == full)
check("[9d] the removal is in the log",
      bcd.list_upload_history()[0]["action"] == "remove"
      and bcd.list_upload_history()[0]["removed"] == ["X.AX"])
upload(workbook(["Z"], 9000), "z.xlsx")
with_z = live()
check("[9e] the next upload's archive doesn't overwrite the one still holding X",
      bcd.load_snapshot(rem["entry"]["archive_path"]) == full)
labels = [s["label"] for s in bcd.list_archived_snapshots()]
check("[9f] ...and the two get distinct labels in the picker", len(labels) == len(set(labels)) == 2)
snap = rem["entry"]["archive_path"]
check("[9g] X is listed as in the archive but missing live",
      bcd.companies_missing_from_live(bcd.load_snapshot(snap), with_z) == ["X.AX"])
rst = bcd.restore_companies(snap, ["X.AX"])
back = live()
check("[9h] X is fully back, its own company_meta included",
      bcd.company_records(back, "X.AX") == bcd.company_records(full, "X.AX")
      and back["company_meta"]["X.AX"] == full["company_meta"]["X.AX"])
check("[9i] Y and Z are untouched by the restore",
      all(bcd.company_records(back, t) == bcd.company_records(with_z, t) for t in ("Y", "Z")))
check("[9j] workbook-level values stay current, not the archive's",
      back["generated_at"] == with_z["generated_at"])
check("[9k] archived first, and logged",
      bcd.load_snapshot(rst["entry"]["archive_path"]) == with_z
      and bcd.list_upload_history()[0]["restored"] == ["X.AX"]
      and bcd.list_upload_history()[0]["restored_from"] == snap)
check("[9l] a company already live, or not in the archive, can't be restored",
      raises(lambda: bcd.restore_companies(snap, ["Y"]))
      and raises(lambda: bcd.restore_companies(snap, ["NOPE"])) and live() == back)
old_schema = copy.deepcopy(full)
old_schema["sections"]["Dividends"] = old_schema["sections"].pop("Retained Earnings")
from_old = bcd.merge_restored_companies(with_z, old_schema, ["X.AX"])
check("[9m] restoring from an archive with the old 'Dividends' section name lands in today's section",
      "Dividends" not in from_old["sections"]
      and "X.AX" in from_old["sections"]["Retained Earnings"]["value_created"])

# Retention: the nightly prune keeps 24 archives.
fresh_volume()
upload(BOOK_A, "a.xlsx")
last_copy = bcd.remove_company("X.AX")["entry"]["archive_path"]
for n in range(30):
    d = live()
    d["generated_at"] = f"2027-01-{n + 1:02d}T00:00:00+00:00"
    bcd.write_live_data(d)
    bcd.archive_current_snapshot()
n_pruned = volume_monitor._prune_research_archive(log=lambda *_: None)
check("[9n] the retention prune still runs, but keeps the last copy of a removed company",
      n_pruned == 6 and os.path.exists(last_copy))

# ======================================================================
print("\nPART 10: the real admin panel")
# ======================================================================
vol10 = fresh_volume()
os.environ["ADMIN_REFRESH_KEY"] = "test-key"
from streamlit.testing.v1 import AppTest
import announce_engine


class FakeUpload:
    def __init__(self, name, data):
        self.name, self._data = name, data

    def getvalue(self):
        return self._data


SCRIPT = f"""
import sys
sys.path.insert(0, {REPO_ROOT!r})
import streamlit as st
import app
st.session_state["full_view_unlocked"] = True
app._load_compounder_data.clear()
app._render_compounder_admin_panel()
"""

announced = []


def panel(at, uploaded=None):
    with mock.patch("streamlit.file_uploader", lambda *a, **k: uploaded), \
            mock.patch.object(announce_engine, "announce_rebuild",
                              side_effect=lambda a, u, **k: announced.append((list(a), list(u))) or {}):
        at.run()
    return at


def panel_text(at):
    return "\n".join([str(e.value) for e in list(at.success) + list(at.warning) + list(at.error)
                      + list(at.caption)] + [d.value.to_csv() for d in at.dataframe])


legacy_live = json.loads(json.dumps(build(BOOK_A)))  # written before company_meta existed
bcd.write_live_data(legacy_live)
at = panel(AppTest.from_string(SCRIPT, default_timeout=100))
check("[10a] the panel renders on data without company_meta, with the fallback text",
      not at.exception and bcd.COMPANY_META_UNKNOWN in panel_text(at))
check("[10b] there is no archive checkbox", not any("rchive" in c.label for c in at.checkbox))

up = FakeUpload("book_b.xlsx", BOOK_B)
at = panel(at, up)
at.button(key="cp_admin_rebuild").click()
at = panel(at, up)
check("[10c] uploading B through the panel keeps Y and refreshes X",
      not at.exception and not at.error
      and bcd.company_records(live(), "Y") == bcd.company_records(legacy_live, "Y")
      and live()["company_meta"]["X.AX"]["source_file"] == "book_b.xlsx")
check("[10d] announce_rebuild was called once, for X only - never Y",
      announced == [([], ["X.AX"])])
check("[10e] the success message counts the kept company",
      "2 tickers now in the data (1 of those carried over from the previous data" in panel_text(at))
check("[10f] the history table shows the upload", "book_b.xlsx" in panel_text(at)
      and "Kept unchanged" in panel_text(at))

at.selectbox(key="cp_admin_remove_pick").select("Y")
at = panel(at)
at.button(key="cp_admin_remove_first").click()
at = panel(at)
check("[10g] one click only asks for confirmation; nothing is removed yet",
      "Y" in live()["tickers"] and "confirm again" in panel_text(at))
at.button(key="cp_admin_remove_confirm").click()
at = panel(at)
check("[10h] the second click removes it", not at.exception and set(live()["tickers"]) == {"X.AX"})
at.multiselect(key="cp_admin_restore_pick").select("Y")
at = panel(at)
at.button(key="cp_admin_restore_btn").click()
at = panel(at)
check("[10i] restoring from the panel brings Y back in full",
      not at.exception
      and bcd.company_records(live(), "Y") == bcd.company_records(legacy_live, "Y"))
check("[10j] removing and restoring announced nothing", len(announced) == 1)
check("[10k] the log has all three actions",
      [e["action"] for e in bcd.list_upload_history()] == ["restore", "remove", "upload"])
check("[10l] nothing public reads company_meta",
      not subprocess.run(["git", "grep", "-l", "company_meta", "--", "*.py", ":!tests/",
                          ":!build_compounder_data.py"], cwd=REPO_ROOT,
                         capture_output=True, text=True).stdout.strip())

import app as _app

mixed = {"sections": {"Fundamentals": {"metrics": [
    met("BF", "New", {"X": 0.1}), met("BF", "Old", {"Y": 0.2})]}}}
check("[10m] a kept company's value in an older column sharing a letter is still found",
      _app._rc_metric_value(mixed, "Fundamentals", "BF", "Y") == (0.2, "num")
      and _app._rc_metric_value(mixed, "Fundamentals", "BF", "X") == (0.1, "num")
      and _app._rc_metric_value(mixed, "Fundamentals", "BF", "Z") == (None, None))

# ======================================================================
print("\nPART 11: no scoring/ranking engine file was touched")
# ======================================================================
BASE = "42b9cf9c7e2b28f4fbdf47b5078a2a979a168097"
ENGINES = ["top100_engine.py", "support_levels_engine.py", "drop_chip_engine.py",
           "rising_stars_engine.py", "temp_setback_engine.py", "commodities_engine.py",
           "industries_engine.py", "scheduler_engine.py"]


def git(*args):
    return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True)


# Compared up to the commit that added this file (or the working tree
# before that commit exists), so later tasks may edit these engines
# without failing this test.
added_in = git("log", "--diff-filter=A", "--format=%H", "--",
               "tests/" + os.path.basename(__file__)).stdout.split()
engine_diff = git("diff", "--name-only", BASE, *added_in[-1:], "--", *ENGINES)
check("[11a] empty diff against 42b9cf9 on all 8 engine files",
      engine_diff.returncode == 0 and engine_diff.stdout == ""
      and all(os.path.exists(os.path.join(REPO_ROOT, f)) for f in ENGINES))

print(f"\nTASK 113 RESULTS: {passed} passed, {failed} failed")
if failed:
    print("SOME TASK 113 FIXTURES FAILED")
    sys.exit(1)
print("ALL TASK 113 FIXTURES PASSED")
