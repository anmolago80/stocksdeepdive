"""
exit_points.py - TASK 112 (Director-directed, 25 Dec 2026)

Owner-only exit-price guidance for researched companies: the owner's own
DCF value times a multiple set by his own quality grade ("don't sell a
good business unless the price is well above intrinsic value; how far
above depends on the quality").

Pure functions only - no I/O, no Streamlit, no app imports. Nothing here
feeds a score, a ranking, a Deep Dive number or an AI prompt.
"""
import math
from datetime import datetime, timedelta, timezone

# ---- The numbers to tune ----
MULTIPLES = {"A": 2.0, "B": 1.5, "C": 1.0}
APPROACH_RATIO = 0.90   # "Approaching" starts at this share of the exit price
STALE_AFTER_DAYS = 365  # research older than this is "Stale"

SET_GRADE = "Set grade"
NO_DCF = "No DCF"
STALE = "Stale"
NO_PRICE = "No price"  # no live price to compare with (not in the Director's list)
EXIT_ZONE = "Exit zone"
APPROACHING = "Approaching"
FAR = "Far"

# Watchlist order. The first three are also sorted by rise_to_exit.
STATUS_ORDER = (EXIT_ZONE, APPROACHING, FAR, STALE, NO_PRICE, NO_DCF, SET_GRADE)
NEAR_EXIT = (EXIT_ZONE, APPROACHING)


def normalize_grade(value):
    """"A"/"B"/"C", or None for anything else."""
    grade = value.strip().upper() if isinstance(value, str) else None
    return grade if grade in MULTIPLES else None


def _positive(value):
    """`value` as a float when it is a real number above zero, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value > 0 else None


def parse_time(value):
    """An ISO timestamp as an aware UTC datetime, or None."""
    try:
        when = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc)


def is_stale(uploaded_at, now):
    """An unknown upload date is not called stale: nothing says it is old.
    The page shows "upload date unknown" next to the DCF instead."""
    when = parse_time(uploaded_at)
    return when is not None and now - when > timedelta(days=STALE_AFTER_DAYS)


def _at_least(price, level):
    """price >= level, not thrown off by float rounding: a 1.10 DCF x 1.5
    is 1.6500000000000001, which a price of 1.65 has reached."""
    return price >= level or math.isclose(price, level, rel_tol=1e-9)


def normalize_price_unit(price, workbook_price):
    """(adjusted_price, unit) - TASK 112 Director fix (25 Dec 2026): a
    London (.L) or other sub-unit listing's workbook DCF/price (column
    P/H) are typed in the listing's own minor unit (pence), while the
    fetched price (snapshot_store/live) comes back in the major unit
    (pounds) - a ~100x mismatch that would silently wreck the exit-
    point comparison. The workbook's own figures (DCF, workbook price)
    are NEVER adjusted - only the fetched price is, to match whichever
    unit the workbook was typed in, by comparing price/workbook_price:
      - in [50, 200]: price reads ~100x too BIG (pence) vs the
        workbook's pounds -> divide by 100 ("div100").
      - in [0.005, 0.02]: price reads ~100x too SMALL (pounds) vs the
        workbook's pence -> multiply by 100 ("mul100").
      - anything else (including a missing price or workbook_price,
        or an ordinary same-unit ratio near 1): left unchanged -
        "native", no guard fired.
    `unit` is a plain key, not display text - compounder_ui.py maps it
    to an i18n string for the exit box."""
    price, workbook_price = _positive(price), _positive(workbook_price)
    if price is None or workbook_price is None:
        return price, "native"
    ratio = price / workbook_price
    if 50 <= ratio <= 200:
        return price / 100, "div100"
    if 0.005 <= ratio <= 0.02:
        return price * 100, "mul100"
    return price, "native"


def evaluate(grade, dcf, price, uploaded_at, now):
    """Everything the display needs for one company. A figure that can't
    be worked out is None, never a stand-in number."""
    grade, dcf, price = normalize_grade(grade), _positive(dcf), _positive(price)
    multiple = MULTIPLES.get(grade)
    exit_price = dcf * multiple if dcf and multiple else None
    approach_price = exit_price * APPROACH_RATIO if exit_price else None

    if grade is None:
        status = SET_GRADE
    elif dcf is None:
        status = NO_DCF
    elif is_stale(uploaded_at, now):
        status = STALE
    elif price is None:
        status = NO_PRICE
    elif _at_least(price, exit_price):
        status = EXIT_ZONE
    elif _at_least(price, approach_price):
        status = APPROACHING
    else:
        status = FAR

    return {
        "status": status, "grade": grade, "multiple": multiple,
        "dcf": dcf, "price": price,
        "exit_price": exit_price, "approach_price": approach_price,
        "price_vs_iv": price / dcf if price and dcf else None,
        "rise_to_exit": exit_price / price - 1 if exit_price and price else None,
    }


def sort_rows(rows):
    """Watchlist order; each row is an evaluate() result plus "ticker"."""
    def key(row):
        by_rise = row["status"] in (EXIT_ZONE, APPROACHING, FAR)
        return (STATUS_ORDER.index(row["status"]),
                row["rise_to_exit"] if by_rise else 0.0, row["ticker"])
    return sorted(rows, key=key)


def near_exit(rows):
    """The "Approaching + exit zone" filter."""
    return [r for r in rows if r["status"] in NEAR_EXIT]
