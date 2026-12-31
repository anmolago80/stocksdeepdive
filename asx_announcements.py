"""
asx_announcements.py

Fix 11 (2026-09-01): shared ASX company-announcements fetcher, used by
both insider_engine.refresh_asx() and portfolio_news_engine's ASX news
feed - previously each had its own copy of the same fetch, both pointed
at the same now-dead endpoint (see below).

The old shared source, `https://www.asx.com.au/asx/1/company/{code}/
announcements`, returns 404 for every ticker (confirmed in last night's
Railway logs, dozens of tickers) - so ASX insider/buy-back rows and ASX
portfolio news have been empty sitewide. The replacement, verified LIVE
from the owner's own browser on 1 Sep 2026, is ASX's own public
announcements search page:

    https://www.asx.com.au/asx/v2/statistics/announcements.do
        ?by=asxCode&asxCode={code}&timeframe=D&period=M6

This returns a plain server-rendered HTML table (not JSON) - Date /
Price sens. / Headline - with each row's own <a> pointing at the PDF:
    https://www.asx.com.au/asx/v2/statistics/displayAnnouncement.do
        ?display=pdf&idsId={idsId}

CAVEAT, same standing one as every other source added this engagement
without this sandbox's own live network access to verify against: the
URL and column shapes above come from the owner's own live browser
testing (not this session's), so the request shape (headers, params) is
best-effort realistic-browser rather than independently confirmed here;
the parser below is written defensively (locates the table by its
header CONTENT - "date" and "headline" both present - not by position/
id/class) for exactly that reason, same discipline scanner_engine.py's
fetchers use for Wikipedia's own table-shape drift.

The ASX WAF (bot-mitigation layer) can return an HTTP 200 "Request
Rejected" page instead of the real table - this is explicitly NOT
"zero announcements": fetch() raises AsxFetchError for it (and for any
other non-200/network failure), so a caller can log/report it plainly
rather than showing "no filings found" for a company that may have
plenty.

TASK 136 (Director-directed, owner-approved, 31 Dec 2026) - ASX's own
announcements search matches on the first 3 CHARACTERS of the code
only; a code longer than 3 (GOLD, NWSLV, SGLLV - a specific share
class of a company whose base ASX code is 3 letters) sent in full
returns "The ASX code you entered does not match any companies code"
every single night, even though the real company (and its real
announcements, correctly filed under the 3-char base code - SGLLV's
own dividend/director-interest notices genuinely sit under "SGL") is
right there. fetch() now sends only `code[:3]` to the search - `code`
itself (the full, un-truncated value the caller passed) is still what
gets logged/keyed everywhere else. Also: a code ASX has fully retired
(MFG, VAU) returns a DIFFERENT page ("Code not in use (MFG)" /
"Currently, no company uses the code", with a list of past companies)
- distinguishable from the generic "does not match" page, and NEVER
the same thing as a transient fetch failure, so it raises its own
AsxCodeNotInUse (never AsxFetchError - see that exception's own
docstring) with whatever past company names the page lists.
"""

import re

import lxml.html
import requests

_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
    "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
               "image/webp,image/apng,*/*;q=0.8"),
}
_TIMEOUT = 10

ANNOUNCEMENTS_URL = "https://www.asx.com.au/asx/v2/statistics/announcements.do"

# The ASX WAF's own rejection page title - HTTP 200, but the body is
# this, not a real announcements table. Checked against the first slice
# of the response body only (cheap, and the real page's <title> is also
# near the top) rather than the whole document.
_WAF_MARKER = "Request Rejected"

# TASK 136: the "code retired" page's own two marker phrases - either
# is enough (the real page likely carries both, but a parser written
# before this was ever seen live shouldn't assume it always will).
_NOT_IN_USE_MARKERS = ("code not in use", "no company uses the code")

_PAGE_SIZE_SUFFIX_RE = re.compile(r"\s*\d+\s*pages?\s*\([\d.,]+\s*[KMkm]?[Bb]\)\s*$")
_IDS_ID_RE = re.compile(r"[?&]idsId=([0-9]+)", re.IGNORECASE)
_DATE_PREFIX_RE = re.compile(r"^(\d{1,2}/\d{1,2}/\d{4})\s*(.*)$")
_COMPANY_HEADING_RE = re.compile(
    r"Company announcements for\s+(.+?)\s*\(([A-Z0-9]{1,6})\)", re.IGNORECASE)

# TASK 136: process-local only (never persisted) - a code's own company
# name is logged the FIRST time fetch() succeeds for it in THIS process,
# never on every subsequent call (every universe's own nightly job is
# one process, so this is "once per code per night", not "once ever").
_logged_codes = set()


class AsxFetchError(Exception):
    """Raised for a detected FAILURE - network error, non-200, the WAF
    rejection page, or a response whose HTML has no table matching the
    expected Date/Headline shape at all (a bigger structural change than
    this parser's content-based matching can absorb). Deliberately
    distinct from a genuine empty result (a real company with zero
    announcements in the window), which is a normal empty list return,
    not an exception - callers must never conflate the two (see the
    module docstring)."""


class AsxCodeNotInUse(Exception):
    """TASK 136 - raised when ASX's own "code not in use" page comes
    back for `code` (a CURRENTLY-valid-shaped request that ASX itself
    says no company uses, e.g. a delisted/renamed/merged-away code like
    MFG or VAU) - deliberately NOT a subclass of AsxFetchError, so an
    existing `except AsxFetchError` call site never silently swallows
    this as a generic transient failure; every caller needs its own
    explicit branch for it (treat as "not listed on ASX", never retry
    for 30 days, no error log - see insider_engine.refresh_asx()/
    portfolio_news_engine._fetch_asx_announcements()).

    `code` - the code ASX itself reported as not in use (the FULL
    original code may differ, if it was truncated to 3 chars for the
    request - see fetch()'s own docstring).
    `past_companies` - [name, ...] of companies the page lists as
    having once used this code, oldest/newest order as the page itself
    shows (never guessed/reordered) - [] if the page's own marker
    phrase was found but no parseable list of names was (still a real
    AsxCodeNotInUse, just with nothing further to show)."""

    def __init__(self, code, past_companies=None):
        self.code = code
        self.past_companies = past_companies or []
        super().__init__(
            f"ASX code not in use: {code}"
            + (f" (previously: {', '.join(self.past_companies)})" if self.past_companies else ""))


def fetch(code, period="M6", log=print):
    """Fetches and parses ASX's own announcements search page for `code`
    (bare ASX code, ".AX" suffix stripped if present) over `period`
    (ASX's own query param on this endpoint - "M6" = 6 months, matching
    the URL verified live). Returns a list of {date, time, headline,
    price_sensitive, pdf_url, idsId} dicts in the page's own (newest-
    first) order, or an empty list for a genuine zero-announcements
    result. Raises AsxFetchError for anything that must NOT be read as
    "no announcements" - see AsxFetchError's own docstring. Raises
    AsxCodeNotInUse for ASX's own "this code is retired" page - see
    that exception's own docstring.

    TASK 136: ASX's own announcements search only ever matches on the
    first 3 characters of whatever code is submitted - a 4+ character
    code (a specific share class, e.g. SGLLV) sent in full gets a
    spurious "does not match" AsxFetchError every time, even though
    its real announcements sit under the 3-char base code (SGLLV's own
    filings are genuinely under "SGL"). The REQUEST below always uses
    `code[:3]`; `code` itself (the caller's own full, un-truncated
    value) is still what's used for logging and in every exception/
    return value below, so a caller never has to re-derive it."""
    code = (code or "").strip().upper().replace(".AX", "")
    if not code:
        raise AsxFetchError("empty ASX code")
    request_code = code[:3]
    try:
        resp = requests.get(
            ANNOUNCEMENTS_URL,
            params={"by": "asxCode", "asxCode": request_code, "timeframe": "D", "period": period},
            headers=_HEADERS, timeout=_TIMEOUT,
        )
    except Exception as e:
        raise AsxFetchError(f"request failed: {e}") from e
    if resp.status_code != 200:
        raise AsxFetchError(f"HTTP {resp.status_code}")
    html = resp.text or ""
    if _WAF_MARKER in html[:4000]:
        raise AsxFetchError("ASX WAF rejection page ('Request Rejected')")
    _lower_slice = html[:4000].lower()
    if any(marker in _lower_slice for marker in _NOT_IN_USE_MARKERS):
        raise AsxCodeNotInUse(code, past_companies=_parse_not_in_use_html(html))
    _log_company_name_once(code, html, log=log)
    return _parse_announcements_html(html)


def _log_company_name_once(code, html, log=print):
    """TASK 136 Part A: logs the real company name ASX's own results
    heading ("Company announcements for <NAME> (<CODE>)") carries, the
    FIRST time this process successfully fetches `code` - lets a
    Railway log reader confirm at a glance which real company a
    truncated/share-class code (GOLD -> GOL, NWSLV -> NWS) actually
    resolved to, without needing to re-derive it from ASX's own site by
    hand. Silently does nothing if the heading isn't found (an
    unexpected page shape - _parse_announcements_html() below is the
    one that raises for that, not this)."""
    if code in _logged_codes:
        return
    _logged_codes.add(code)
    m = _COMPANY_HEADING_RE.search(html)
    if m:
        log(f"[asx_announcements] {code}: {m.group(1).strip()} ({m.group(2).strip()})")


def _parse_not_in_use_html(html):
    """[name, ...] of past companies from ASX's own "code not in use"
    page - the first <ul>/<ol> list found AFTER the marker phrase's own
    position in the raw HTML (a reasonable, defensible structure for a
    page this module has never seen live - see the module docstring's
    standing caveat; searching only the remainder after the marker,
    rather than the first list anywhere on the page, avoids picking up
    an unrelated nav/footer list that happens to come first in the
    document). [] if no such list is found, or the marker phrase itself
    can't be located in the raw HTML - AsxCodeNotInUse is still raised
    either way, just with nothing further to show."""
    lower_html = html.lower()
    marker_pos = -1
    for marker in _NOT_IN_USE_MARKERS:
        pos = lower_html.find(marker)
        if pos != -1 and (marker_pos == -1 or pos < marker_pos):
            marker_pos = pos
    if marker_pos == -1:
        return []
    try:
        doc = lxml.html.fromstring(html[marker_pos:])
    except Exception:
        return []
    for list_el in doc.xpath("//ul | //ol"):
        items = [
            (li.text_content() or "").strip()
            for li in list_el.xpath(".//li")
        ]
        items = [i for i in items if i]
        if items:
            return items
    return []


def _split_date_time(cell_text):
    """'01/09/2026 8:26 AM' -> ('01/09/2026', '8:26 AM'). A cell with no
    recognizable leading D/M/YYYY date just comes back as (None, None) -
    a row this happens on is skipped by the caller rather than stored
    with a garbage date."""
    cell_text = (cell_text or "").strip()
    m = _DATE_PREFIX_RE.match(cell_text)
    if not m:
        return None, None
    date_part, rest = m.group(1), m.group(2).strip()
    return date_part, (rest or None)


def _parse_announcements_html(html):
    """Locates the announcements table by CONTENT (a header row whose
    text contains both "date" and "headline"), not by position, id, or
    class - this endpoint's exact markup couldn't be confirmed ahead of
    a live run (see the module docstring's caveat), so matching on the
    one thing genuinely unlikely to change - the columns actually being
    called "Date" and "Headline" - is the resilient choice, same
    discipline scanner_engine.py's own fetchers use for Wikipedia. Stops
    at the FIRST such table and returns whatever rows it has (possibly
    zero, for a genuinely empty result) - it does not keep hunting past
    a legitimate match. Raises AsxFetchError if NO table on the page
    matches at all (a bigger shape change than this can absorb, not a
    "zero announcements" result)."""
    try:
        doc = lxml.html.fromstring(html)
    except Exception as e:
        raise AsxFetchError(f"HTML parse failed: {e}") from e

    for table in doc.xpath("//table"):
        header_cells = table.xpath(".//tr[1]//th | .//tr[1]//td")
        header_text = " ".join((c.text_content() or "").strip().lower() for c in header_cells)
        if "date" not in header_text or "headline" not in header_text:
            continue

        out = []
        for row in table.xpath(".//tr")[1:]:
            cells = row.xpath("./td")
            if len(cells) < 3:
                continue
            date_part, time_part = _split_date_time(cells[0].text_content())
            if not date_part:
                continue
            sens_text = (cells[1].text_content() or "").strip()
            headline_cell = cells[2]
            headline = (headline_cell.text_content() or "").strip()
            headline = _PAGE_SIZE_SUFFIX_RE.sub("", headline).strip()
            if not headline:
                continue
            pdf_url, ids_id = None, None
            anchors = headline_cell.xpath(".//a[@href]")
            if anchors:
                href = anchors[0].get("href") or ""
                if href:
                    pdf_url = href if href.startswith("http") else f"https://www.asx.com.au{href}"
                    m = _IDS_ID_RE.search(href)
                    if m:
                        ids_id = m.group(1)
            out.append({
                "date": date_part,
                "time": time_part,
                "headline": headline,
                "price_sensitive": bool(sens_text),
                "pdf_url": pdf_url,
                "idsId": ids_id,
            })
        return out

    raise AsxFetchError("no Date/Headline announcements table found on the page")
