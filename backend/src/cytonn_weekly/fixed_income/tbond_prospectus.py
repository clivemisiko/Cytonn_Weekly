"""CBK's Treasury bond prospectuses: the terms of a bond offered for sale, published before its auction.

CBK's treasury bonds page (cbk_auctions.TBOND_LISTING) links one PDF per offer under
"treasury_bonds_prospectuses".  A one-bond prospectus (checked on the re-opening of FXD1/2020/015, offered 26 Nov to 9 Dec
2026) prints a block of labelled lines: issue number, tenor with the years left to maturity, coupon, withholding tax,
maturity date, period of sale, auction and settlement dates, and the amount.  A prospectus for several bonds prints the
same lines with one value per bond, in the order of the issue numbers (checked on seven of September 2026 to January 2027
and on the August 2026 infrastructure bonds).  A switch auction's prospectus is refused.

The week's prospectus is the one whose period of sale opens in that week (Monday to Friday).  The file name carries the
settlement date, not the day the offer opened, so the newest few files are read and the dates come from inside them.
"""

from __future__ import annotations

import io
import json
import re
from datetime import date, datetime
from typing import Any, Callable, Optional
from urllib.parse import urljoin

import pdfplumber

from cytonn_weekly.common.http import http_get, http_post
from cytonn_weekly.fixed_income.cbk_auctions import AJAX_URL, TBOND_LISTING, latest_pdf_links

Getter = Callable[[str], bytes]
Poster = Callable[[str, dict[str, str]], bytes]

PROSPECTUS_FOLDER = "treasury_bonds_prospectuses"
PROSPECTUS_PAGE = "https://centralbank.go.ke/historical-treasury-bonds-issues/"
_PROSPECTUS_POST_ID = "16333"
_NONCE = re.compile(r'StatisticsServerSide\s*=\s*\{[^}]*"nonce"\s*:\s*"([0-9A-Za-z]+)"')
_ROW_PDF = re.compile(r"""href=\\?["']([^"'\\]+\.pdf)""", re.I)
_ROWS_PER_CALL = 100
NEWEST_FILES = 6   # how many of the listing's newest prospectuses are read to find the week's

_CODE = re.compile(r"[A-Z]{3}\d/\d{4}/\d{1,3}")
_DATE = r"(\d{1,2})-([A-Za-z]{3,9})[- ](\d{4})"   # "15-Dec-2026", and "30-July 2026" as the August 2026 file prints it


def _line(text: str, label: str) -> Optional[str]:
    """What follows a label on its line ("COUPON RATES 12.7560" -> "12.7560"), None if the label is not printed."""
    m = re.search(rf"^\s*{label}\s+(.+?)\s*$", text, flags=re.M | re.I)
    return m.group(1) if m else None


def _days(text: Optional[str]) -> list[date]:
    return [datetime.strptime(f"{d}-{m[:3]}-{y}", "%d-%b-%Y").date() for d, m, y in re.findall(_DATE, text or "")]


def _day(text: Optional[str]) -> Optional[date]:
    return next(iter(_days(text)), None)


def _numbers(text: Optional[str]) -> list[float]:
    return [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text or "")]


def parse_prospectus(text: str) -> dict[str, Any]:
    """The terms of a prospectus: the offer's, and each bond's under ``bonds`` in the order printed.  A one-bond
    prospectus has its bond's terms at the top level too.  Raises ValueError for a switch auction, for a file that is not
    a prospectus and for one that lacks a term or does not print one for every bond."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    # Some files print a stray page number above the title ("5"); nothing longer is stepped over.
    head = lines[1] if len(lines) > 1 and lines[0].isdigit() else next(iter(lines), "")
    if not head.upper().startswith("PROSPECTUS"):
        raise ValueError(f"the file does not open as a prospectus (it opens: {head[:60]!r})")
    if "SWITCH" in head.upper():
        raise ValueError("it is a switch auction, an exchange of one bond for another, which this part does not cover")
    codes = _CODE.findall(_line(text, r"ISSUE NUMBER\s*\(S\)") or "")
    if not codes:
        raise ValueError("no bond's issue number could be read")
    # The years to maturity sit on the TENOR line or wrap onto the next, but always above the coupons.
    years = [float(y) for y in re.findall(r"\(([\d.]+)\s*years", re.split(r"^\s*COUPON", text, flags=re.M | re.I)[0], flags=re.I)]
    coupons = _numbers(_line(text, r"COUPON RATES?(?:\s*\(%\))?"))
    taxes = _numbers(_line(text, r"WITHHOLDING TAX(?:\s*\(%\))?"))
    amount = re.search(r"([\d.,]+)\s*(billion|million)", _line(text, "AMOUNT") or "", flags=re.I)
    sale = _days(_line(text, "PERIOD OF SALE"))
    one = len(codes) == 1
    tenor = re.search(r"(\d+)\s*YEAR", head, flags=re.I)
    bonds = [{
        "issue": code,
        "years_to_maturity": years[n] if len(years) == len(codes) else None,
        "tenor_years": (int(tenor.group(1)) if tenor else None) if one else int(code.rsplit("/", 1)[1]),
        "coupon_pct": coupons[n] if len(coupons) == len(codes) else None,
        "withholding_tax_pct": taxes[n] if len(taxes) == len(codes) else None,
    } for n, code in enumerate(codes)]
    out: dict[str, Any] = {
        **(bonds[0] if one else {}),
        "issue": ", ".join(codes),
        "bonds": bonds,
        "kind": "reopening" if "RE-OPEN" in head.upper() else "tap" if "TAP" in head.upper() else "new issue",
        "title": head,
        "fixed_coupon": "FIXED COUPON" in " ".join(lines[:4]).upper(),
        "purpose": _line(text, "PURPOSE"),
        "maturity_date": _day(_line(text, "MATURITY DATES?")) if one else None,
        "sale_start": sale[0] if len(sale) == 2 else None,
        "sale_end": sale[1] if len(sale) == 2 else None,
        "auction_date": _day(_line(text, "AUCTION DATE")),
        "settlement_date": _day(_line(text, "SETTLEMENT DATE")),
        "amount_bn": (float(amount.group(1).replace(",", "")) / (1 if amount.group(2).lower() == "billion" else 1000)
                      if amount else None),
    }
    missing = [k for k in ("years_to_maturity", "coupon_pct") if any(b[k] is None for b in bonds)]
    missing += [k for k in ("sale_start", "auction_date", "settlement_date", "amount_bn") if out[k] is None]
    if missing:
        raise ValueError("a term could not be read: " + ", ".join(missing))
    return out


def _pdf_text(data: bytes) -> str:
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return "\n".join(p.extract_text() or "" for p in pdf.pages[:1])   # the terms are on the first page


def _ajax_prospectus_links(get: Getter = http_get, post: Poster = http_post) -> list[str]:
    """PDF URLs from the prospectuses DataTable (post_id 16333) on /historical-treasury-bonds-issues/."""
    page = get(PROSPECTUS_PAGE).decode("utf-8", errors="replace")
    nonce = _NONCE.search(page)
    if not nonce:
        return []
    out: list[str] = []
    for call in range(10):
        form = {"action": "statistics_datatable", "nonce": nonce.group(1), "post_id": _PROSPECTUS_POST_ID,
                "field_names": "[]", "stats_filters": "{}", "draw": str(call + 1),
                "start": str(call * _ROWS_PER_CALL), "length": str(_ROWS_PER_CALL)}
        reply = json.loads(post(AJAX_URL, form).decode("utf-8", errors="replace"))
        rows = reply.get("data") if isinstance(reply, dict) else None
        if not isinstance(rows, list):
            break
        for row in rows:
            for cell in row:
                for href in _ROW_PDF.findall(str(cell)):
                    url = urljoin("https://centralbank.go.ke/", href)
                    if url not in out:
                        out.append(url)
        if len(rows) < _ROWS_PER_CALL:
            break
    return out


def fetch_prospectuses(start: date, end: date, get: Getter = http_get, post: Poster = http_post) -> dict[str, Any]:
    """The prospectuses whose period of sale opens from ``start`` to ``end``, newest first.

    ``unread`` lists the newest files that could not be read, each with its reason and its place in the listing (0 is the
    newest): such a file may be this week's.
    """
    links = latest_pdf_links(get(TBOND_LISTING).decode("utf-8", errors="replace"), PROSPECTUS_FOLDER)
    if not links:
        links = _ajax_prospectus_links(get=get, post=post)
    found: list[dict[str, Any]] = []
    unread: list[dict[str, str]] = []
    for rank, url in enumerate(links[:NEWEST_FILES]):
        try:
            terms = parse_prospectus(_pdf_text(get(url)))
        except Exception as exc:  # noqa: BLE001 - one unreadable file must not hide the others
            unread.append({"file": url.rsplit("/", 1)[-1], "why": f"{type(exc).__name__}: {exc}", "rank": rank})
            continue
        if start <= terms["sale_start"] <= end:
            found.append({**terms, "url": url})
    found.sort(key=lambda p: p["sale_start"], reverse=True)
    return {"listing_url": TBOND_LISTING, "start": start.isoformat(), "end": end.isoformat(), "prospectuses": found,
            "unread": unread}
