"""REIT unit prices from the NSE Unquoted Securities Platform (Ibuka) weekly summary PDF.

NSE publishes one PDF per week, on Fridays, at a predictable address with no
listing page (confirmed 2026-10-02: the 4, 11, 18 and 25 Sept 2026 files exist,
dates in between 404):

    https://www.nse.co.ke/wp-content/uploads/Unquoted-Securities-Platform-Ibuka-Weekly-Summary_DD-MM-YYYY.pdf

so the fetcher constructs the filename and walks back day by day to the latest
one.  The PDF has a text layer; pdfplumber extracts the securities table, but
kerns digits apart ("2 9.65", "8 ,674,903,573"), which common.formatting's
clean_pdf_number repairs.

The report-facing table shows what the report shows: the unit price and the
gain (or loss) from the Kshs 20.0 inception price (see COLUMNS).  The year-end
and year-ago prices and the week's volume are carried in the raw rows for the
REITs paragraph; week-on-week changes and market cap for reference only.  A summary that cannot be found leaves that change empty
and says why; nothing is interpolated.
"""

from __future__ import annotations

import io
import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Callable, Optional

import pdfplumber

from cytonn_weekly.common.formatting import PCT, PRICE, TEXT, clean_pdf_number, pct_change
from cytonn_weekly.common.http import NotFound, http_get_pdf

URL_PATTERN = "https://www.nse.co.ke/wp-content/uploads/Unquoted-Securities-Platform-Ibuka-Weekly-Summary_{:%d-%m-%Y}.pdf"
SOURCE_NAME = "NSE USP (Ibuka) weekly summary"
MAX_LOOKBACK_DAYS = 14
# The year-start summary: NSE published none between 5 Dec 2025 and January 2026 (summaries came every second Friday then), so the
# search for it goes on, Fridays only, up to this many days before 31 December.
BASE_FRIDAY_LOOKBACK_DAYS = 63
BASE_EXACT_WITHIN_DAYS = 7   # a base summary dated further back than this from 31 December is flagged to the analyst

# (row key, name in the report, name as printed in the PDF)
REITS: list[tuple[str, str, str]] = [
    ("ACORN_D", "Acorn D-REIT", "ACORN D-REIT"),
    ("ACORN_I", "Acorn I-REIT", "ACORN I-REIT"),
    ("FAHARI", "ILAM Fahari I-REIT", "ILAM FAHARI-I REIT"),
]

# Content and precision follow Cytonn Weekly #45.2026 (published 2026-11-15, issue 899), whose REITs paragraph reads:
# "Acorn D-REIT and I-REIT traded at Kshs 29.7 and Kshs 24.4 per unit, respectively ... The performance represented a
# 48.3% and 22.2% gain for the D-REIT and I-REIT, respectively, from the Kshs 20.0 inception price", and "ILAM Fahari
# I-REIT closed at Kshs 13.8 per unit ... representing a 31.0% loss from the Kshs 20.0 inception price".
#   price, 1 dp: Ibuka's 29.65 prints as 29.7 (round-half-up, not half-to-even).
#   gain, 1 dp, from the UNROUNDED price, rounded half up once at the end: (29.65 - 20) / 20 = 48.25, printed 48.3%.
#     (#38.2026 printed 48.5% and 22.0%, which are the gains on the rounded 29.7 and 24.4; #45.2026 is the newer
#     practice and the one the team confirmed.)
INCEPTION_PRICE = Decimal("20.0")
PRICE_DECIMALS = 1
COLUMNS = [
    {"key": "name", "label": "REIT", "fmt": TEXT},
    {"key": "price", "label": "Unit price (Kshs)", "fmt": PRICE, "decimals": PRICE_DECIMALS},
    {"key": "inception_gain_pct", "label": "Gain from Kshs 20.0 inception price", "fmt": PCT, "decimals": 1},
]

Getter = Callable[[str], bytes]


def ibuka_url(d: date) -> str:
    return URL_PATTERN.format(d)


def inception_gain_pct(price: Optional[float]) -> Optional[float]:
    """% gain (negative: loss) from the Kshs 20.0 inception price, on the price as Ibuka prints it, not as it is rounded."""
    if price is None:
        return None
    return float((Decimal(repr(price)) - INCEPTION_PRICE) / INCEPTION_PRICE * 100)


def _norm_reit_name(s: str) -> str:
    """Collapse hyphens and whitespace so 'ILAM FAHARI-I REIT' matches 'ILAM FAHARI I-REIT' etc."""
    return " ".join(s.replace("-", " ").split()).upper()


def _volume(cell: Optional[str]) -> Optional[float]:
    """Units traded in the week: NSE prints "-" for none, which is 0; an empty cell is not known."""
    return 0.0 if (cell or "").strip() in ("-", "–", "—") else clean_pdf_number(cell)


def year_before(day: date) -> date:
    return day.replace(year=day.year - 1, day=28 if (day.month, day.day) == (2, 29) else day.day)


def parse_tables(tables: list[list[list[Optional[str]]]]) -> dict[str, dict[str, Optional[float]]]:
    """{PDF security name: {"price", "market_cap", "volume"}} for every REIT row in pdfplumber's tables."""
    # Map normalised name -> canonical PDF name so small hyphen/spacing variations in the PDF still match.
    wanted = {_norm_reit_name(pdf_name): pdf_name for _, _, pdf_name in REITS}
    found: dict[str, dict[str, Optional[float]]] = {}
    for table in tables:
        for row in table:
            if not row or not row[0]:
                continue
            name = _norm_reit_name(str(row[0]))
            canonical = wanted.get(name)
            if canonical is None:
                continue
            if len(row) >= 9:
                # Security | Segment | High | Low | Closing unit price | Volume | Turnover | Issued units | Market cap
                price, volume, cap = row[4], row[5], row[8]
            elif len(row) == 8:
                # The 2025 layout has no Segment column: Security | High | Low | Closing unit price | Volume | Turnover | Issued units | Market cap
                price, volume, cap = row[3], row[4], row[7]
            else:
                continue
            found[canonical] = {"price": clean_pdf_number(price), "market_cap": clean_pdf_number(cap),
                                "volume": _volume(volume)}
    return found


def parse_as_of(text: str) -> Optional[str]:
    m = re.search(r"WEEKLY SUMMARY AS AT (\d{2})/(\d{2})/(\d{4})", text or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None


def parse_pdf(pdf_bytes: bytes) -> dict[str, Any]:
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        tables = [t for p in pdf.pages for t in p.extract_tables()]
        text = pdf.pages[0].extract_text() if pdf.pages else ""
    return {"as_of": parse_as_of(text), "reits": parse_tables(tables)}


def latest_summary(on_or_before: date, get: Getter = http_get_pdf, lookback: int = MAX_LOOKBACK_DAYS,
                   fridays_up_to: int = 0) -> Optional[tuple[date, str, dict[str, Any]]]:
    """(date, url, parsed) of the newest weekly summary on or before the date, or None within ``lookback`` days.

    With ``fridays_up_to`` the search goes on past ``lookback``, to that many days back, looking at Fridays only (the summaries are
    Friday's), so a long search is not hundreds of requests."""
    for k in range(max(lookback, fridays_up_to) + 1):
        d = on_or_before - timedelta(days=k)
        if k > lookback and d.weekday() != 4:
            continue
        url = ibuka_url(d)
        try:
            body = get(url)
        except NotFound:
            continue
        return d, url, parse_pdf(body)
    return None


def missing_reits(today: date) -> dict[str, Any]:
    """The result when NSE has published no summary in the lookback window: every REIT row empty and saying why, and one warning.

    NSE skips weeks at times, and an older summary is then used with its date (see ``fetch_reits``). With none this far back
    the draft goes on without the REITs paragraph and says so."""
    why = f"NSE has published no Ibuka weekly summary in the {BASE_FRIDAY_LOOKBACK_DAYS} days to {today.isoformat()}"
    rows = [{"reit": key, "name": name, "price": None, "inception_gain_pct": None, "prior_price": None, "ytd_base_price": None,
             "wow_pct": None, "ytd_pct": None, "year_ago_price": None, "volume": None, "market_cap_kes_bn": None, "error": why}
            for key, name, _ in REITS]
    return {"as_of": None, "source_url": None, "prior_url": None, "ytd_url": None, "ytd_base_as_of": None, "prior_as_of": None,
            "year_ago_as_of": None, "rows": rows, "missing": True,
            "warnings": [f"{why}, so the REITs paragraph and chart are left out. Add them by hand once NSE publishes the summary, "
                         "then draft again."]}


def fetch_reits(today: Optional[date] = None, get: Getter = http_get_pdf) -> dict[str, Any]:
    """REIT rows for the week ending on or before ``today``.

    Returns {"as_of", "source_url", "prior_url", "ytd_url", the dates of the summaries compared with, "rows", "warnings"}.
    When NSE has skipped weeks, the newest summary it has is used, dated, with a warning, as the published weekly does
    (#49.2026 printed 27 November's figures). With none in ``BASE_FRIDAY_LOOKBACK_DAYS``, returns ``missing_reits``.
    """
    today = today or date.today()
    current = latest_summary(today, get, fridays_up_to=BASE_FRIDAY_LOOKBACK_DAYS)
    if current is None:
        return missing_reits(today)
    cur_date, cur_url, cur = current
    warnings: list[str] = []
    if (today - cur_date).days > MAX_LOOKBACK_DAYS:
        warnings.append(f"NSE has published no Ibuka weekly summary since {cur_date.isoformat()}, so the REIT figures are as at "
                        "that date. Check for a newer one before publishing.")
    # The week before is looked for from a week back, or from six days back when the summary is not a Friday's
    # (a holiday Friday's week is summarised on the day before), so the earlier Friday is not stepped over.
    prior = latest_summary(cur_date - timedelta(days=7 if cur_date.weekday() == 4 else 6), get)
    year_end = date(cur_date.year - 1, 12, 31)
    base = latest_summary(year_end, get, fridays_up_to=BASE_FRIDAY_LOOKBACK_DAYS)
    year_ago = latest_summary(year_before(cur_date), get)
    if year_ago is None:
        warnings.append(f"no Ibuka summary found for the two weeks to {year_before(cur_date).isoformat()}; the y/y change is left out")
    if prior is None:
        warnings.append("previous week's Ibuka summary not found; w/w change (not in the report table) left empty")
    if base is None:
        warnings.append(f"no Ibuka summary found for the end of {cur_date.year - 1}; "
                        "the YTD change is left out")
    elif (year_end - base[0]).days > BASE_EXACT_WITHIN_DAYS:
        warnings.append(f"the last Ibuka summary of {cur_date.year - 1} is dated {base[0].isoformat()}, not the year end: "
                        "the YTD change runs from that date")

    rows = []
    for key, name, pdf_name in REITS:
        now = cur["reits"].get(pdf_name)
        row: dict[str, Any] = {"reit": key, "name": name, "price": None, "inception_gain_pct": None,
                               "prior_price": None, "ytd_base_price": None, "wow_pct": None, "ytd_pct": None,
                               "year_ago_price": None, "volume": None,
                               "market_cap_kes_bn": None, "error": None}
        if not now or now["price"] is None:
            row["error"] = f"{pdf_name} not found in the {cur_date.isoformat()} summary"
            rows.append(row)
            continue
        row["price"] = now["price"]
        row["inception_gain_pct"] = inception_gain_pct(now["price"])
        if now["market_cap"] is not None:
            row["market_cap_kes_bn"] = now["market_cap"] / 1e9
        row["volume"] = now.get("volume")
        if year_ago:
            row["year_ago_price"] = (year_ago[2]["reits"].get(pdf_name) or {}).get("price")
        if prior:
            row["prior_price"] = (prior[2]["reits"].get(pdf_name) or {}).get("price")
            row["wow_pct"] = pct_change(row["price"], row["prior_price"])
        if base:
            row["ytd_base_price"] = (base[2]["reits"].get(pdf_name) or {}).get("price")
            row["ytd_pct"] = pct_change(row["price"], row["ytd_base_price"])
        rows.append(row)
    return {
        "as_of": cur["as_of"] or cur_date.isoformat(), "source_url": cur_url,
        "prior_url": prior[1] if prior else None, "ytd_url": base[1] if base else None,
        "ytd_base_as_of": base[0].isoformat() if base else None,
        "prior_as_of": prior[0].isoformat() if prior else None,
        "year_ago_as_of": year_ago[0].isoformat() if year_ago else None,
        "rows": rows, "warnings": warnings,
    }
