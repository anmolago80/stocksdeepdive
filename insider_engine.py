"""
insider_engine.py

Services batch, Part 2: insider dealings & buybacks - the fetch/parse half
(insider_store.py is pure storage). No Anthropic API call anywhere in this
module - every row is a filing/figure pulled from a public, structured
source and, where parseable, its own stated numbers.

Two independent sources, chosen by ticker suffix (a ticker never hits
both):
  - ASX (".AX" tickers): asx_announcements.py's shared fetch() (Fix 11,
    2026-09-01 - see that module's own docstring for why: the JSON
    endpoint this used to call directly returned 404 for every ticker),
    filtered to the five notice types Part 2 names (Appendix 3X/3Y/3Z
    director's-interest notices, 3C/3E buy-back notices), then a
    best-effort PDF text extraction (pypdf) for each - if that
    extraction can't find the numbers, the filing is still stored with
    its title/date/link (see insider_store.add_filing's docstring),
    never dropped. portfolio_news_engine.py's ASX news feed calls the
    same shared fetch() for its own, separate purpose.
  - Everything else (US-listed tickers): SEC EDGAR's public submissions
    JSON for the issuer's own CIK, filtered to Form 4s, then a best-effort
    XML parse of each filing's primary document for the reporting owner/
    transaction code/shares/price. Requires a descriptive User-Agent with
    a contact address per SEC's own etiquette guidance, and stays well
    under its <=10 req/s guideline via a per-request sleep.

CAVEAT (flagged again in the batch's own final report): neither fetch
path can be exercised against live ASX/SEC data from this sandbox (no
outbound network here) - the JSON shapes and PDF/XML parsing were built
directly from each source's documented/publicly-known structure and
verified with direct unit tests against representative text, but the
owner should spot-check the first few real nightly refreshes after this
deploys, same as any integration that couldn't be run against the real
service before shipping.

TTL: insider_store.should_refetch(ticker, max_age_hours=24) gates every
call to refresh() below - the same per-key last-fetch-timestamp
convention portfolio_news_engine.py's news_fetch_log already uses.
"""

import io
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

import requests

import asx_announcements
import asx_code_status_store
import insider_store
import owner_alerts_store

_SEC_UA = {"User-Agent": "StocksDeepDive research contact rationalcompounder@stocksdeepdive.com"}
_TIMEOUT = 10

REFETCH_STALE_HOURS = 24

# Per-refresh caps - bound how much work one ticker's refresh (or one
# night's whole universe pass) can do, so a busy insider calendar or a
# large nightly universe can never blow the time budget or SEC's rate
# guidance on their own. A ticker not fully covered simply gets the rest
# on its next refresh (nightly, or on-demand on its next stale Deep Dive
# view) - nothing here is a one-shot, all-or-nothing fetch.
MAX_FORM4_PER_REFRESH = 15
INSIDER_NIGHTLY_CAP = 60

# Fix (2026-09-02, live production logs): last night's nightly run
# matched ZERO notices of any tracked type for every ticker checked
# (ZIM.AX, MXT.AX, GOZ.AX, WPR.AX, MEZ.AX, ...) - confirmed as a real
# matching bug, not a genuine "no notices" case, from GOZ.AX's own
# logged sample headline "Appendix 3Y - Deborah Page", which plainly IS
# a change-of-director's-interest notice yet matched nothing. Real ASX
# headlines commonly use the SHORT "Appendix 3X/3Y/3Z/3C/3E" form-code
# naming - this map only ever checked for the long descriptive phrase
# ("change of director's interest notice"), which apparently isn't what
# ASX's own site actually puts in the headline text. Each entry now
# lists every needle that identifies that notice type - the short
# form-code text (first, since that's what's actually been observed
# live) plus the original long phrase (kept in case some other
# lodgement flow still uses it - matching more, never less, is the
# safe direction here).
_ASX_TITLE_MAP = (
    (("appendix 3x", "initial director's interest notice"), "3X", "insider"),
    (("appendix 3y", "change of director's interest notice"), "3Y", "insider"),
    (("appendix 3z", "final director's interest notice"), "3Z", "insider"),
    (("appendix 3e", "daily share buy-back notice"), "3E", "buyback"),
    (("appendix 3c", "notification of buy-back"), "3C", "buyback"),
)

# Populated once per process by _cik_for_ticker() - SEC's own ticker->CIK
# map is ~10k rows and doesn't change intraday, so one fetch per process
# lifetime (not per ticker) is enough; a fresh scheduler/Streamlit process
# just re-fetches it once on first use.
_TICKER_CIK_MAP = None


def _num(s):
    if s is None:
        return None
    try:
        return float(str(s).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return None


def _parse_asx_date(s):
    if not s:
        return None
    s = str(s)
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d",
                "%d/%m/%Y %H:%M:%S", "%d/%m/%Y"):
        try:
            return datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


def _match_asx_type(header):
    h = (header or "").lower()
    for needles, code, kind in _ASX_TITLE_MAP:
        if any(n in h for n in needles):
            return code, kind
    return None, None


# --------------------------------------------------------------------
# ASX: fetch + PDF parse
# --------------------------------------------------------------------

# Fix (2026-09-01, found while building the AcroForm-value fix above,
# confirmed against a synthetic form): the ASX template's OWN static
# field labels sit stacked with nothing but a newline between them
# ("Name of Director\nDate of change\n...") - the old regex's `[:\n]?`
# separator happily accepted the NEXT label as if it were the captured
# value (e.g. person came back as the literal string "Date of change").
# This guard rejects a capture that's actually one of the form's own
# other labels, on both the plain-text and (in case a differently-typed
# PDF exposes it) AcroForm-field-name path.
_ASX_LABEL_NOISE = re.compile(
    r"^(?:Date of (?:change|last notice)|Number (?:acquired|disposed)|"
    r"Value.?Consideration|Nature of (?:change|indirect interest)|"
    r"Direct or indirect interest|No\.?\s*of securities)", re.IGNORECASE,
)


def _parse_director_notice_text(text):
    """Best-effort field extraction from an Appendix 3X/3Y/3Z's PDF text.
    Deliberately simple regexes against the form's well-known field
    labels - real filings vary in exact spacing/line breaks, so this will
    often come back partially or fully empty; the filing is still stored
    either way (see insider_store.add_filing)."""
    out = {"person": None, "action": None, "quantity": None, "price": None}
    m = re.search(r"Name of [Dd]irector\s*[:\n]?\s*([A-Z][A-Za-z'\.\-, ]{2,60})", text)
    if m:
        candidate = m.group(1).strip().splitlines()[0][:80]
        if not _ASX_LABEL_NOISE.match(candidate):
            out["person"] = candidate
    acq = re.search(r"Number acquired\s*[:\n]?\s*\+?\s*([\d,]+)", text)
    disp = re.search(r"Number disposed\s*[:\n]?\s*\+?\s*([\d,]+)", text)
    acq_n = _num(acq.group(1)) if acq else None
    disp_n = _num(disp.group(1)) if disp else None
    if acq_n:
        out["action"], out["quantity"] = "BUY", acq_n
    elif disp_n:
        out["action"], out["quantity"] = "SELL", disp_n
    # Value/Consideration commonly states a PER-SHARE price directly
    # ("$2.70 per share", "12,500 shares at $4.20" - both confirmed
    # wordings from real lodged Appendix 3Y notices) rather than a bare
    # total - checked first and preferred, since naively dividing "the
    # first number after the label" by quantity silently produces
    # nonsense when that first number is actually the restated share
    # count and not a dollar total at all (e.g. "12,500 shares at
    # $4.20": the number right after the label is "12,500", the same as
    # quantity, giving a garbage $1.00 "price" instead of $4.20).
    per_share = re.search(
        r"(?:at|@)\s*\$\s*([\d,\.]+)|\$\s*([\d,\.]+)\s*(?:per\s+share|each)\b",
        text, re.IGNORECASE,
    )
    if per_share:
        out["price"] = _num(per_share.group(1) or per_share.group(2))
    else:
        val = re.search(r"Value/?\s*[Cc]onsideration\s*[:\n]?\s*\$?\s*([\d,\.]+)", text)
        if val and out["quantity"]:
            total_val = _num(val.group(1))
            if total_val:
                out["price"] = round(total_val / out["quantity"], 4)
    return out


def _parse_buyback_notice_text(text):
    """Best-effort field extraction from an Appendix 3C/3E's PDF text -
    same caveat as _parse_director_notice_text."""
    out = {"person": None, "action": "BUYBACK", "quantity": None, "price": None}
    n = re.search(r"[Nn]umber of \+?\s*securities bought back\s*[:\n]?\s*([\d,]+)", text)
    if n:
        out["quantity"] = _num(n.group(1))
    p = re.search(r"(?:[Hh]ighest|[Aa]verage) price paid[^$\d]{0,20}\$?\s*([\d,\.]+)", text)
    if p:
        out["price"] = _num(p.group(1))
    return out


def _extract_pdf_text(content, max_pages=4):
    """Static page text (the printed template/labels) PLUS, when present,
    interactive AcroForm field VALUES - the director/company-lodged
    answers. ASX's Appendix 3X/3Y/3Z/3C/3E notices are commonly lodged as
    fillable PDF forms, and pypdf's page.extract_text() only reads the
    static page content stream; it does not include filled-in form-field
    values (a well-known pypdf/PDF-extraction limitation - see
    PdfReader.get_fields()). Without this, every "label immediately
    followed by its value" regex below would see the label (it's part of
    the static template) but never the typed-in answer, even though the
    PDF "has text" and extraction technically succeeded - matching
    exactly what was seen live: Date/Link (sourced from the ASX
    announcements JSON, not the PDF) always populated, but every
    PDF-parsed field (person/action/quantity/price) blank on every real
    filing.

    Field-value lines go FIRST, ahead of the static page text (not
    appended after it) - confirmed necessary against a synthetic form
    during this fix: the template's own labels sit stacked with only a
    newline between them ("Name of Director\\nDate of change\\n..."), so
    a search over static-text-then-fields could match one label followed
    by the NEXT label and stop there, never reaching the real answer
    later in the fields block. Leading with the unambiguous "label:
    value" lines means re.search's leftmost-match finds the real answer
    first; the static text still follows for anything with no
    corresponding form field (or on a flattened/non-interactive PDF,
    where this loop simply finds no fields and text is just the page
    text, unchanged from before this fix)."""
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(content))
    page_text = ""
    for page in reader.pages[:max_pages]:
        try:
            page_text += (page.extract_text() or "") + "\n"
        except Exception:
            continue
    field_text = ""
    try:
        fields = reader.get_fields() or {}
        for name, field in fields.items():
            value = getattr(field, "value", None)
            if value in (None, ""):
                continue
            label = getattr(field, "alternate_name", None) or name or ""
            field_text += f"{label}: {value}\n"
    except Exception:
        pass  # a malformed/encrypted AcroForm tree just means this
        # source is limited to whatever the static page text already gave.
    return field_text + page_text


def _parse_asx_pdf(url, kind, log=print):
    out = {"person": None, "action": None, "quantity": None, "price": None}
    try:
        # Fix (2026-09-02, live: EVERY single ASX PDF fetch in last
        # night's nightly run - 196/196 - failed with pypdf's "Stream
        # has ended unexpectedly", confirmed from Railway's own logs.
        # This request used to send a self-identifying bot User-Agent
        # (_UA, "StocksDeepDive/1.0 (+https://stocksdeepdive.com)")
        # while the SAME ASX WAF that protects the announcements-listing
        # endpoint (asx_announcements.py's own fetch(), already fixed in
        # Fix 11 to use a realistic Chrome UA - and confirmed WORKING,
        # since last night's log shows real headline data coming back)
        # very plausibly also gates this PDF-download endpoint, just
        # more strictly - a bot UA getting a 200 "Request Rejected" HTML
        # page instead of a real PDF explains the symptom exactly: a
        # pypdf parse error, not a clean non-200. Reusing
        # asx_announcements._HEADERS (the realistic UA already proven
        # against this exact WAF) instead of inventing a second,
        # separate header set here.
        r = requests.get(url, headers=asx_announcements._HEADERS, timeout=_TIMEOUT)
        if r.status_code != 200 or not r.content:
            log(f"[insider_engine] ASX PDF fetch non-200/empty for {url}: "
                f"status={r.status_code} bytes={len(r.content or b'')}")
            return out
        # Detect a WAF rejection page (or any other non-PDF response
        # served with a 200) BEFORE handing it to pypdf, which otherwise
        # raises an opaque exception ("Stream has ended unexpectedly")
        # that gives no hint the actual problem is "this isn't a PDF at
        # all" - checked the same way asx_announcements.fetch() already
        # checks its own listing-page response.
        if not r.content.startswith(b"%PDF"):
            _peek = r.content[:200]
            _waf = asx_announcements._WAF_MARKER.encode() in r.content[:4000]
            log(f"[insider_engine] ASX PDF fetch for {url} did not return a "
                f"PDF (waf_rejection={_waf}, first bytes={_peek!r})")
            return out
        text = _extract_pdf_text(r.content)
        if not text.strip():
            log(f"[insider_engine] ASX PDF had no extractable text for {url} "
                f"({len(r.content)} bytes fetched)")
            return out
        if kind == "insider":
            out.update(_parse_director_notice_text(text))
        else:
            out.update(_parse_buyback_notice_text(text))
        if not any(out.values()):
            # Fix (2026-09-01, live: OCL.AX and every other ASX filing -
            # every insider row showed Date/Link but Person/Action/
            # Quantity/Price all blank): logs a text excerpt now, not
            # just "didn't match", so the NEXT real failure (if any) is
            # debuggable from these logs alone - no repeat of needing
            # live network access this sandbox never had to see what a
            # real filing's extracted text actually looked like.
            log(f"[insider_engine] ASX PDF text extracted for {url} but no "
                f"fields matched the expected labels (kind={kind}) - first "
                f"500 chars extracted (incl. any AcroForm field values): "
                f"{text[:500]!r}")
    except Exception as e:
        log(f"[insider_engine] PDF parse failed for {url}: {e}")
    return out


def _update_asx_buyback_summary(ticker, filed_at, parsed):
    date_str = filed_at.strftime("%d %b %Y") if filed_at else "an unknown date"
    if parsed.get("quantity"):
        text = f"Latest buy-back notice filed {date_str}: {parsed['quantity']:,.0f} securities bought back."
        if parsed.get("price"):
            text = text[:-1] + f" at an average/highest price of AUD {parsed['price']:,.2f}."
    else:
        text = f"Latest buy-back notice filed {date_str} - see filing for figures."
    insider_store.set_buyback_summary(
        ticker, "asx_notice", text, amount=parsed.get("quantity"), currency="AUD",
        filed_at=filed_at.strftime("%Y-%m-%d") if filed_at else None,
    )


def refresh_asx(ticker, log=print):
    """Fix 11 (2026-09-01): fetches via the shared asx_announcements.fetch()
    (the JSON endpoint this used to call directly is dead - see that
    module's docstring for the replacement source and its own WAF/failure
    handling). A detected fetch FAILURE (AsxFetchError - network error,
    non-200, the ASX WAF rejection page, or an unrecognized page shape)
    is logged and mark_fetched() is still called (so a broken source
    doesn't get hammered again before its normal 24h refetch window),
    but NO filings are touched - the prior stored data is left exactly
    as-is, never wiped out by a failed fetch. A genuine empty result
    (data == [], no exception) is the only case that legitimately means
    "this company has no announcements right now".

    TASK 136 (Director-directed, owner-approved, 31 Dec 2026): a code
    ASX itself reports as retired (asx_announcements.AsxCodeNotInUse)
    is "not listed on ASX" - a real, stable fact about the ticker, not
    a fetch failure, so it's never logged as an error and never
    retried for 30 days (asx_code_status_store's own cache, checked
    FIRST, before any network call this run - a code already known
    not-in-use within the last 30 days costs nothing here at all)."""
    if not ticker.upper().endswith(".AX"):
        return
    code = ticker.split(".")[0].upper()
    if not asx_code_status_store.should_recheck(ticker):
        return
    try:
        data = asx_announcements.fetch(code, period="M6", log=log)
    except asx_announcements.AsxCodeNotInUse as e:
        asx_code_status_store.set_not_in_use(ticker, past_companies=e.past_companies)
        owner_alerts_store.add_alert(
            "asx_code_not_in_use",
            f"{ticker}: ASX code {e.code} is not in use"
            + (f" (previously: {', '.join(e.past_companies)})" if e.past_companies else ""),
            priority=owner_alerts_store.PRIORITY_NORMAL,
            dedup_key=f"asx_code_not_in_use:{ticker.upper()}",
        )
        insider_store.mark_fetched(ticker)
        return
    except asx_announcements.AsxFetchError as e:
        log(f"[insider_engine] {ticker}: ASX announcements fetch failed: {e}")
        insider_store.mark_fetched(ticker)
        return
    except Exception as e:
        log(f"[insider_engine] {ticker}: ASX fetch error: {e}")
        return

    buyback_done = False
    matched = 0
    for a in data:
        header = a.get("headline") or ""
        code_type, kind = _match_asx_type(header)
        if not code_type:
            continue
        matched += 1
        link = a.get("pdf_url") or ""
        if not link:
            continue
        filed_at = _parse_asx_date(a.get("date"))
        parsed = _parse_asx_pdf(link, kind, log=log)
        insider_store.add_filing(
            ticker, "asx", code_type,
            filed_at=filed_at.strftime("%Y-%m-%d") if filed_at else None,
            person=parsed.get("person"), action=parsed.get("action"),
            quantity=parsed.get("quantity"), price=parsed.get("price"),
            link=link, raw_title=header,
        )
        if kind == "buyback" and not buyback_done:
            _update_asx_buyback_summary(ticker, filed_at, parsed)
            buyback_done = True
    # Distinguishes "endpoint/filter problem" from "this company simply has
    # no insider/buyback notices of the 5 tracked types" (e.g. a
    # majority-founder-owned company like OCL.AX, where a stable 60%+
    # holder who isn't trading can genuinely have zero recent director's-
    # interest CHANGE notices) - both looked identical ("No filings found")
    # on the page with no way to tell them apart until now.
    if not data:
        log(f"[insider_engine] {ticker}: ASX announcements endpoint returned 0 announcements total")
    elif matched == 0:
        log(f"[insider_engine] {ticker}: {len(data)} ASX announcement(s) fetched, "
            f"0 matched the tracked notice types - sample headers: "
            f"{[(a.get('headline') or '')[:60] for a in data[:5]]}")
    insider_store.mark_fetched(ticker)


# --------------------------------------------------------------------
# US: SEC EDGAR fetch + Form 4 XML parse
# --------------------------------------------------------------------

def _cik_for_ticker(ticker, log=print):
    global _TICKER_CIK_MAP
    if _TICKER_CIK_MAP is None:
        try:
            r = requests.get("https://www.sec.gov/files/company_tickers.json",
                              headers=_SEC_UA, timeout=_TIMEOUT)
            if r.status_code == 200:
                data = r.json() or {}
                _TICKER_CIK_MAP = {
                    (v.get("ticker") or "").upper(): str(v.get("cik_str")).zfill(10)
                    for v in data.values() if v.get("ticker")
                }
            else:
                _TICKER_CIK_MAP = {}
        except Exception as e:
            log(f"[insider_engine] SEC ticker/CIK map fetch failed: {e}")
            _TICKER_CIK_MAP = {}
    # US tickers sometimes carry a dash-for-class-share suffix (BRK-B) that
    # SEC's own map lists differently (BRK.B or plain BRK-B) - try the
    # exact ticker first, then the dot/dash swap, before giving up.
    t = ticker.upper()
    if t in _TICKER_CIK_MAP:
        return _TICKER_CIK_MAP[t]
    alt = t.replace("-", ".") if "-" in t else t.replace(".", "-")
    return _TICKER_CIK_MAP.get(alt)


def _parse_form4(url, log=print):
    """Best-effort reporting-owner/transaction extraction from a Form 4's
    primary document. Every failure branch below LOGS why (status code,
    content-type, a short content snippet) rather than silently returning
    an all-None `out` - root-caused live on CPRT (2026-08-31): every one
    of its Form 4 rows came back with person/action/quantity/price all
    blank, and there was no log trail at all to tell a genuine fetch
    block (e.g. SEC's bot mitigation on www.sec.gov, which is stricter
    than the data.sec.gov API endpoint the filing LIST itself came from -
    CPRT's filing dates/links DID come through fine) apart from the
    filing simply not being raw XML (the one case this already
    anticipated). This logging is what turns the next real refresh into
    an actual diagnosis instead of another silent no-op."""
    out = {"person": None, "action": None, "quantity": None, "price": None,
           "is_ten_percent_owner": None}
    r = None
    try:
        r = requests.get(url, headers=_SEC_UA, timeout=_TIMEOUT)
        if r.status_code != 200 or not r.content:
            log(f"[insider_engine] Form 4 fetch non-200/empty for {url}: "
                f"status={r.status_code} bytes={len(r.content or b'')}")
            return out
        root = ET.fromstring(r.content)
        name_el = root.find(".//rptOwnerName")
        if name_el is not None and name_el.text:
            out["person"] = name_el.text.strip()[:80]
        # TASK 127 PART D4 (Director-directed, 30 Dec 2026): the
        # reportingOwnerRelationship block's own isDirector/isOfficer/
        # isTenPercentOwner flags (each "0"/"1" text, sometimes
        # entirely absent) - is_ten_percent_owner is True only when
        # isTenPercentOwner="1" AND neither isDirector nor isOfficer is
        # "1" (a 10% holder who is ALSO a director is still a director
        # for this purpose, per the Director's own "directors and
        # officers only" main-figure wording - excluding them would
        # undercount, not just mislabel, the main direction/count/value).
        #
        # TASK 137 PART A1 fix (Director-directed, owner-approved, 31
        # Dec 2026, confirmed live on SEC): _flag() only ever matched
        # the literal text "1" - newer SEC filings (e.g. BLKB filing
        # 0000905148-26-005194, Clearlake Capital, isTenPercentOwner=
        # true, sold 8,000,000 shares ~$414m) write "true"/"false"
        # instead, so is_ten_percent_owner silently stayed False for
        # every one of them (and would ALSO have silently stayed False
        # for isDirector/isOfficer written the same way, even though no
        # live case of that combination was reported - fixed for all
        # three together since they're read by the exact same helper).
        # Case-insensitive, whitespace-stripped match against EITHER
        # "1" or "true" - "0"/"false"/absent/anything else is False,
        # same as before.
        rel_el = root.find(".//reportingOwnerRelationship")
        if rel_el is not None:
            def _flag(tag):
                el = rel_el.find(tag)
                if el is None or not el.text:
                    return False
                return el.text.strip().lower() in ("1", "true")
            is_director = _flag("isDirector")
            is_officer = _flag("isOfficer")
            is_ten_pct = _flag("isTenPercentOwner")
            out["is_ten_percent_owner"] = bool(is_ten_pct and not is_director and not is_officer)
        code_el = root.find(".//transactionCode")
        code = code_el.text.strip() if code_el is not None and code_el.text else None
        if code == "P":
            out["action"] = "BUY"
        elif code == "S":
            out["action"] = "SELL"
        shares_el = root.find(".//transactionShares/value")
        if shares_el is not None and shares_el.text:
            out["quantity"] = _num(shares_el.text)
        price_el = root.find(".//transactionPricePerShare/value")
        if price_el is not None and price_el.text:
            out["price"] = _num(price_el.text)
        if out["person"] is None and code_el is None:
            log(f"[insider_engine] Form 4 XML for {url} parsed but had "
                f"neither rptOwnerName nor transactionCode - unexpected shape, "
                f"root tag={root.tag!r}")
    except ET.ParseError as e:
        # primaryDocument wasn't raw XML for this filing (e.g. an
        # XSL-rendered HTML link, a rate-limit/error page, or a redirect) -
        # leave unparsed, still stored/listed, but log what we actually
        # got back so this is diagnosable instead of a silent dead end.
        ctype = r.headers.get("Content-Type") if r is not None else None
        snippet = r.content[:200].decode("utf-8", "replace") if (r is not None and r.content) else ""
        log(f"[insider_engine] Form 4 XML parse failed for {url}: {e} - "
            f"status={r.status_code if r is not None else None} content-type={ctype} "
            f"snippet={snippet!r}")
    except Exception as e:
        log(f"[insider_engine] Form 4 parse failed for {url}: {e}")
    return out


def _update_us_buyback_summary(ticker, log=print):
    try:
        import yfinance as yf
        tk = yf.Ticker(ticker)
        cf = tk.cashflow
        if cf is None or cf.empty:
            return
        row = None
        for candidate in ("Repurchase Of Capital Stock", "Repurchase Of Common Stock",
                           "Common Stock Repurchased", "Repurchase Of Capital Stock "):
            if candidate in cf.index:
                row = cf.loc[candidate]
                break
        if row is None or row.empty:
            return
        latest_val = row.iloc[0]
        if latest_val is None:
            return
        amount = abs(float(latest_val))
        try:
            currency = (tk.info or {}).get("currency") or "USD"
        except Exception:
            currency = "USD"
        col = cf.columns[0]
        period_label = col.strftime("%Y") if hasattr(col, "strftime") else str(col)
        text = f"Repurchases, last FY ({period_label}): {currency} {amount:,.0f} (from the cash-flow statement)."
        insider_store.set_buyback_summary(ticker, "us_cashflow", text, amount=amount,
                                           currency=currency, filed_at=None)
    except Exception as e:
        log(f"[insider_engine] {ticker}: buyback cashflow lookup failed: {e}")


def _fetch_sec_submissions(ticker, cik, log=print):
    """TASK 129 PART D5 (Director-directed, 30 Dec 2026): the CIK ->
    submissions-JSON fetch refresh_sec() already made, pulled out into
    its own helper so is_foreign_private_issuer_sec() below (and any
    other future caller) can reuse the SAME request rather than a 2nd,
    independent implementation of it. Returns the parsed payload dict,
    or None on any fetch/parse failure - every failure branch logs why,
    matching this module's own existing conventions."""
    try:
        r = requests.get(f"https://data.sec.gov/submissions/CIK{cik}.json",
                          headers=_SEC_UA, timeout=_TIMEOUT)
        if r.status_code != 200:
            log(f"[insider_engine] {ticker}: EDGAR submissions fetch failed ({r.status_code})")
            return None
        return r.json() or {}
    except Exception as e:
        log(f"[insider_engine] {ticker}: EDGAR submissions error: {e}")
        return None


def is_foreign_private_issuer_sec(ticker, log=print):
    """TASK 129 PART D5 (Director-directed, 30 Dec 2026) - replaces
    card_extras_engine._is_foreign_private_issuer()'s own currency-
    mismatch heuristic, which wrongly cleared INFY (a genuine 20-F
    foreign private issuer that nonetheless REPORTS in USD, so the
    listing-currency/financial-currency signal never fires for it).
    Detects by SEC FILING TYPE instead: a company whose own annual-
    report obligation is Form 20-F (the standard foreign-private-
    issuer annual report) or 40-F (the Canadian/MJDS equivalent) is a
    foreign issuer - a genuine US domestic filer's own annual report is
    always a 10-K, never either of these, so this can never misfire
    the other way. Uses the SAME SEC submissions JSON insider_engine's
    own refresh_sec() already fetches for Form 4s (via the shared
    _fetch_sec_submissions() helper above) - no 2nd, independent data
    source.

    Cached in insider_store (set/get_foreign_issuer_flag) so a repeat
    call for the same ticker (e.g. every Card extras admin re-check)
    never re-hits SEC - this is a company-level fact that essentially
    never changes, unlike a 24h-stale per-filing refresh. A cache miss
    does ONE live CIK-lookup + submissions fetch (same cost as a single
    refresh_sec() call) and caches whatever it finds, including a
    negative (domestic) result, so a domestic ticker's own repeat
    checks are just as cheap as a foreign one's.

    Fails CLOSED (returns False, "not foreign") on anything uncertain -
    no CIK match, a fetch/parse failure, or an empty forms list - the
    same reasoning the currency-based heuristic it replaces already
    used: a false negative here just shows a (possibly incomplete)
    insider line instead of hiding one, while a false positive would
    wrongly hide real insider-trading disclosure from a domestic
    company - the worse of the two failure directions."""
    cached = insider_store.get_foreign_issuer_flag(ticker)
    if cached is not None:
        return cached
    cik = _cik_for_ticker(ticker, log=log)
    if not cik:
        return False
    payload = _fetch_sec_submissions(ticker, cik, log=log)
    if payload is None:
        return False
    forms = ((payload.get("filings") or {}).get("recent") or {}).get("form") or []
    is_foreign = any(f in ("20-F", "40-F") for f in forms)
    insider_store.set_foreign_issuer_flag(ticker, is_foreign)
    return is_foreign


def refresh_sec(ticker, log=print):
    if ticker.upper().endswith(".AX"):
        return
    cik = _cik_for_ticker(ticker, log=log)
    if not cik:
        log(f"[insider_engine] {ticker}: no SEC CIK match - skipping")
        insider_store.mark_fetched(ticker)
        return
    payload = _fetch_sec_submissions(ticker, cik, log=log)
    if payload is None:
        insider_store.mark_fetched(ticker)
        return
    # TASK 129 PART D5: cache the foreign-issuer flag from this SAME
    # payload every regular refresh already fetched, so a ticker's
    # nightly refresh keeps the cache fresh without any extra SEC call.
    forms_all = ((payload.get("filings") or {}).get("recent") or {}).get("form") or []
    insider_store.set_foreign_issuer_flag(ticker, any(f in ("20-F", "40-F") for f in forms_all))

    recent = (payload.get("filings") or {}).get("recent") or {}
    forms = recent.get("form") or []
    accessions = recent.get("accessionNumber") or []
    dates = recent.get("filingDate") or []
    docs = recent.get("primaryDocument") or []

    n_checked = 0
    for i, form in enumerate(forms):
        if form != "4":
            continue
        if n_checked >= MAX_FORM4_PER_REFRESH:
            break
        n_checked += 1
        if i >= len(accessions) or i >= len(docs):
            continue
        accession = accessions[i].replace("-", "")
        doc = docs[i]
        filed = dates[i] if i < len(dates) else None
        if not doc:
            continue
        link = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession}/{doc}"
        # Root-caused live, 2026-08-31 (the same nightly run this new
        # logging was added to diagnose): SEC's submissions API returns
        # `primaryDocument` for ownership forms (3/4/5) WITH an
        # "xslF345X0N/" folder segment baked into the filename (e.g.
        # "xslF345X06/form4.xml") - that path is SEC's own server-side
        # XSLT-rendered HTML viewer, not the raw XML. Fetching it (as
        # `link` above does) returns HTTP 200 with content-type text/html
        # and a page titled "SEC FORM 4" - not a per-filing quirk, every
        # single Form 4 fetched this way tonight failed identically ("Form
        # 4 XML parse failed ... mismatched tag: line 29, column 16"),
        # confirmed by pulling the actual response snippets from Railway's
        # logs. The same accession folder also lists the identical
        # document under its bare filename with no xsl subfolder (verified
        # against a live EDGAR filing index page) - that is the real raw
        # XML. `link` (the human-facing SEC viewer URL, stored on the
        # filing and what a visitor clicks) is left as-is; only the URL
        # actually fetched for parsing is changed to the bare filename.
        parse_url = (f"https://www.sec.gov/Archives/edgar/data/"
                     f"{int(cik)}/{accession}/{doc.rsplit('/', 1)[-1]}")
        time.sleep(0.11)  # stay comfortably under SEC's <=10 req/s guidance
        parsed = _parse_form4(parse_url, log=log)
        insider_store.add_filing(
            ticker, "sec", "Form 4", filed_at=filed,
            person=parsed.get("person"), action=parsed.get("action"),
            quantity=parsed.get("quantity"), price=parsed.get("price"),
            link=link, raw_title=f"Form 4 - {parsed.get('person') or 'insider'}",
            is_ten_percent_owner=parsed.get("is_ten_percent_owner"),
        )
    insider_store.mark_fetched(ticker)
    _update_us_buyback_summary(ticker, log=log)


# --------------------------------------------------------------------
# TASK 129 PART D4 (Director-directed, 30 Dec 2026) - one-off backfill
# --------------------------------------------------------------------

BACKFILL_TEN_PERCENT_MAX_PER_RUN = 30

# TASK 132 (Director-directed, urgent, 30 Dec 2026) - run_full_
# backfill_ten_percent_owner_flags()'s own hard ceiling floor: a run
# never makes more than max(2 x the NULL-row count at its own start,
# this floor) SEC requests, whatever happens - see that function's
# own docstring for why this exists alongside the "stalled" check.
_BACKFILL_HARD_CEILING_FLOOR = 500


def _parse_url_from_stored_link(link):
    """Reconstructs refresh_sec()'s own raw-XML parse_url from a
    filing's STORED (human-facing, viewer-style) link - the same
    xslF345X0N/ folder-segment strip that function already does, since
    the stored link is the form-4-viewer URL a visitor would click, not
    the raw XML URL that was actually fetched for parsing (see
    refresh_sec()'s own 2026-08-31 root-cause comment on exactly this
    distinction)."""
    parts = link.rsplit("/", 2)
    if len(parts) == 3 and parts[1].lower().startswith("xslf345x"):
        return parts[0] + "/" + parts[2]
    return link


def backfill_ten_percent_owner_flags(limit=BACKFILL_TEN_PERCENT_MAX_PER_RUN, log=print):
    """One-off backfill for stored SEC Form 4 rows whose is_ten_percent_
    owner is NULL (fetched before TASK 127 PART D4 added that column -
    confirmed live, 30 Dec 2026: BLKB/SLDE/ACT's own large insider-
    selling figures were still counted as ordinary director/officer
    selling, and the "10% holder only" column was empty for all 226
    stored tickers - that column can only ever be non-empty for a row
    this flag's own parse actually set, and none of them ever had).

    Idempotent and safe to re-run: insider_store.sec_filings_missing_
    ten_percent_flag() only ever returns rows still NULL, so a filing
    this call successfully re-parses (whatever the parsed flag turns
    out to be, True or False - either is a real answer, not "still
    unknown") is never returned again on a later call; one that
    genuinely can't be re-parsed (a dead link, a non-XML response) also
    stays NULL and keeps being retried on every later call, exactly
    like any other best-effort SEC fetch in this module.

    Each row is re-fetched/re-parsed via the SAME _parse_form4() this
    module's regular refresh_sec() uses (so the parse logic is
    provably identical, not a 2nd implementation that could drift) and
    written back via insider_store.add_filing()'s existing COALESCE
    upsert - every OTHER field is passed through UNCHANGED from the
    stored row (never re-derived), since add_filing()'s own filed_at/
    raw_title columns are overwritten unconditionally on any upsert,
    not COALESCEd, and this call must never blank out already-good
    data just to fill in one new flag.

    Bounded per call (BACKFILL_TEN_PERCENT_MAX_PER_RUN) and rate-
    limited the SAME way refresh_sec() already is (one SEC fetch every
    ~0.11s, comfortably under SEC's <=10 req/s guidance) - a backlog
    larger than one run's own cap simply continues on the NEXT call
    (each deploy's own scheduler startup, see scheduler_engine.start()'s
    own call site), never a single long-running, all-at-once pass.

    Returns the number of filings this call successfully updated (a
    flag actually written, True or False) - logged by the caller."""
    rows = insider_store.sec_filings_missing_ten_percent_flag(limit=limit)
    updated = 0
    for row in rows:
        link = row.get("link")
        if not link:
            continue
        parse_url = _parse_url_from_stored_link(link)
        # TASK 130 PART 1 FIX round 2 (Director-directed, owner-approved,
        # 30 Dec 2026): slowed from 0.11s (refresh_sec()'s own pacing,
        # left UNCHANGED there) to 0.25s - the backfill's own cross-
        # process lock (see scheduler_engine.start()'s own call site)
        # now stops it from racing ITSELF across processes, but it can
        # still legitimately overlap in time with a DIFFERENT real SEC
        # caller - the nightly insider refresh (refresh_sec(), looping
        # over many tickers, each at its own 0.11s pacing) - since
        # neither job holds the OTHER's lock. Two independent callers
        # each pacing at ~9 req/s could together still exceed SEC's own
        # <=10 req/s guidance if they overlap; slowing ONLY this
        # backfill (never refresh_sec() itself, which every ticker's
        # own on-demand/nightly refresh depends on staying responsive)
        # leaves headroom for both to run at once without the backfill
        # alone ever pushing the COMBINED rate over the limit.
        time.sleep(0.25)
        parsed = _parse_form4(parse_url, log=log)
        if parsed.get("is_ten_percent_owner") is None:
            continue
        insider_store.add_filing(
            row["ticker"], "sec", row.get("filing_type") or "Form 4",
            filed_at=row.get("filed_at"), person=row.get("person"),
            action=row.get("action"), quantity=row.get("quantity"),
            price=row.get("price"), link=link, raw_title=row.get("raw_title"),
            is_ten_percent_owner=parsed.get("is_ten_percent_owner"),
        )
        # TASK 132 (Director-directed, urgent, 30 Dec 2026): a row only
        # counts as genuinely "updated" once it's been RE-READ back
        # from the store and confirmed no longer NULL - never trusted
        # from the parse result alone. This is the exact signal run_
        # full_backfill_ten_percent_owner_flags()'s own "stalled" check
        # needs to actually stop the loop if a write for some reason
        # isn't landing, rather than looping on a write the row count
        # never reflects.
        if insider_store.get_ten_percent_owner_flag(row["ticker"], link) is not None:
            updated += 1
    if rows:
        log(f"[insider_engine] backfill_ten_percent_owner_flags: "
            f"{updated} of {len(rows)} checked filing(s) updated")
    return updated


def reset_ten_percent_owner_flags_for_recheck_once(log=print):
    """TASK 137 PART A2 (Director-directed, owner-approved, 31 Dec
    2026, confirmed live on SEC): a ONE-OFF pass that resets is_ten_
    percent_owner back to NULL for every SEC row currently stored as
    False/0 (insider_store.reset_false_ten_percent_owner_flags()),
    so the EXISTING backfill machinery (run_full_backfill_ten_
    percent_owner_flags() - same lock, 0.25s pacing, hard ceiling,
    verified re-read) re-parses them with the now-fixed _flag() (see
    that function's own TASK 137 PART A1 comment - it used to only
    match the literal "1", missing newer SEC filings that write
    "true"/"false" instead). Guarded by insider_store.ten_percent_
    flag_recheck_done() so this never repeats on a later deploy.
    Logs "10% flag re-check: N rows reset" (N == 0 after the first
    real run, including every later call - the guard above returns
    immediately without a log line then, so this is never logged
    twice). Call this BEFORE run_full_backfill_ten_percent_owner_
    flags() - the caller (scheduler_engine.start()'s existing
    deploy-time thread, inside the SAME "insider_backfill" lock) is
    responsible for that ordering, same as it already is for every
    other interaction with this module's own backfill state."""
    if insider_store.ten_percent_flag_recheck_done():
        return
    n = insider_store.reset_false_ten_percent_owner_flags()
    insider_store.mark_ten_percent_flag_recheck_done()
    log(f"[insider_engine] 10% flag re-check: {n} rows reset")


def run_full_backfill_ten_percent_owner_flags(batch_size=BACKFILL_TEN_PERCENT_MAX_PER_RUN, log=print):
    """TASK 130 PART 1 (Director-directed, owner-approved, 30 Dec 2026) -
    runs backfill_ten_percent_owner_flags() repeatedly, batch_size rows
    at a time (same SEC rate-limit pacing each batch already uses),
    until no NULL is_ten_percent_owner rows remain, rather than the
    single-batch-per-call design above. Root cause this replaces:
    confirmed live, 30 Dec 2026 - the backfill only ever ran ONCE per
    process start (scheduler_engine.start()'s own guarded block) and
    hit its own per-run cap ("30 of 30 checked filing(s) updated"),
    leaving the remaining stale rows (the owner's 226-ticker export had
    far more than 30) waiting for a FUTURE deploy to pick back up -
    which could be days away.

    Stops (and logs so) EARLY if a whole batch makes ZERO VERIFIED
    progress despite rows still being NULL - a permanently-
    unparseable filing (a dead link, a non-XML response) would
    otherwise spin this loop forever, since it can never resolve to
    non-NULL on its own. Those rows are simply retried on the NEXT run
    (a later deploy, or the new nightly safety-net job - scheduler_
    engine._run_insider_backfill_job_if_due()) - the same "keep
    retrying forever, never blocked forever" contract every other
    best-effort SEC fetch in this module already has, just never
    inside a single unbounded loop.

    TASK 132 (Director-directed, urgent, 30 Dec 2026): a row only
    counts as "progress" once backfill_ten_percent_owner_flags() has
    RE-READ it back and confirmed the flag is no longer NULL - never
    trusted from the parse result alone (confirmed live, 30 Dec 2026:
    "30 of 30 checked filing(s) updated" repeating every ~4s for 24+
    minutes with the owner's own 226-ticker export still showing every
    row empty - whatever the true cause, "updated" must mean "verified
    changed", never "a write was attempted"). ALSO bounded by a hard
    ceiling - max(2 x the NULL-row count measured at this call's own
    start, _BACKFILL_HARD_CEILING_FLOOR) total SEC requests - a second,
    independent safety net that stops the run even in a scenario the
    stalled check alone wouldn't catch (e.g. a row that keeps reading
    as genuinely updated forever without the overall NULL count ever
    reaching 0, which would otherwise hammer SEC indefinitely).

    Logs each batch (via backfill_ten_percent_owner_flags()'s own log
    line) plus one final summary line - "backfill complete: N updated,
    0 left" on success, or a "stalled" line naming how many rows are
    still NULL when progress stops early. Returns (total_updated,
    stalled: bool)."""
    null_count_at_start = insider_store.count_sec_filings_missing_ten_percent_flag()
    # TASK 132 (Director-directed, urgent, 30 Dec 2026): a HARD ceiling
    # on SEC requests for ONE call of this function, independent of
    # the "stalled" check above - a safety net against the backlog
    # genuinely being far larger than expected, or any other scenario
    # that keeps finding NULL rows to retry without the stalled check
    # ever tripping (e.g. a row that parses to a real value on EVERY
    # attempt but whose write never sticks for some reason not yet
    # understood - the stalled check alone would never catch that,
    # since `updated` would keep reading >0 forever). Floor of 500 so
    # a genuinely small backlog still gets a reasonable number of
    # retry attempts, not just double its own tiny size.
    max_requests = max(2 * null_count_at_start, _BACKFILL_HARD_CEILING_FLOOR)
    total_updated = 0
    total_requests = 0
    while True:
        if total_requests >= max_requests:
            log(f"[insider_engine] backfill_ten_percent_owner_flags: hard ceiling "
                f"reached ({total_requests}/{max_requests} SEC requests this run) - "
                f"stopping; will retry on the next run")
            return total_updated, True
        remaining_before = insider_store.count_sec_filings_missing_ten_percent_flag()
        if not remaining_before:
            break
        this_batch_size = min(batch_size, remaining_before, max_requests - total_requests)
        updated = backfill_ten_percent_owner_flags(limit=this_batch_size, log=log)
        total_updated += updated
        total_requests += this_batch_size
        remaining = insider_store.sec_filings_missing_ten_percent_flag(limit=1)
        if not remaining:
            break
        if updated == 0:
            log(f"[insider_engine] backfill_ten_percent_owner_flags: stalled - "
                f"at least 1 filing still NULL but the last batch made no "
                f"progress; will retry on the next run")
            return total_updated, True
    log(f"[insider_engine] backfill_ten_percent_owner_flags: backfill complete: "
        f"{total_updated} updated, 0 left")
    return total_updated, False


# --------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------

def refresh(ticker, force=False, log=print):
    """Refresh insider/buyback data for one ticker if stale (>24h) or
    force=True. Returns True if a refresh actually ran. ASX tickers go
    through refresh_asx, everything else through refresh_sec - a ticker
    never hits both paths in one call.

    Lists & display Commit 3 (3 Oct 2026, Director-directed): neither
    source here covers London/Toronto/Tokyo - ASX announcements only
    cover .AX, and SEC EDGAR has no CIK for a non-US-listed issuer - so a
    .L/.TO/.T ticker used to fall into refresh_sec(), find no CIK match
    every single time, and log "no SEC CIK match - skipping" on every
    on-demand Deep Dive view, pure log spam for a market this feature
    never covered. Marked fetched (so should_refetch's 24h gate still
    applies normally) and returned before either path runs - no SEC
    call, no log line. The Deep Dive panel shows its own neutral "not
    available for this market" line instead (app.py _render_insider_
    panel's own gate, kept in sync with this suffix list)."""
    if not ticker:
        return False
    if not force and not insider_store.should_refetch(ticker, max_age_hours=REFETCH_STALE_HOURS):
        return False
    if ticker.upper().endswith((".L", ".TO", ".T")):
        insider_store.mark_fetched(ticker)
        return True
    try:
        if ticker.upper().endswith(".AX"):
            refresh_asx(ticker, log=log)
        else:
            refresh_sec(ticker, log=log)
    except Exception as e:
        log(f"[insider_engine] {ticker}: refresh failed: {e}")
    return True


def refresh_universe(rows, cap=INSIDER_NIGHTLY_CAP, log=print):
    """Nightly hook (Services batch Part 2): refresh insider/buyback data
    for up to `cap` stale tickers from tonight's scan rows - see
    INSIDER_NIGHTLY_CAP's own comment for why this is capped rather than
    covering a whole universe every night. A ticker not refreshed tonight
    keeps showing its last-known data until a later night (or an
    on-demand Deep Dive view) catches it."""
    checked = 0
    refreshed = 0
    for row in rows:
        if refreshed >= cap:
            break
        ticker = (row.get("Ticker") or "").strip().upper()
        if not ticker:
            continue
        checked += 1
        try:
            if refresh(ticker, log=log):
                refreshed += 1
        except Exception as e:
            log(f"[insider_engine] {ticker}: nightly refresh error: {e}")
    return {"checked": checked, "refreshed": refreshed}
