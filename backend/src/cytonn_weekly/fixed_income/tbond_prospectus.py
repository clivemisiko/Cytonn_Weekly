"""CBK's Treasury bond prospectuses: the terms of a bond offered for sale, published before its auction.

CBK's treasury bonds page (cbk_auctions.TBOND_LISTING) links one PDF per offer under
"treasury_bonds_prospectuses".  A one-bond prospectus (checked on the re-opening of FXD1/2020/015, offered 26 Nov to 9 Dec
2026) prints a block of labelled lines: issue number, tenor with the years left to maturity, coupon, withholding tax,
maturity date, period of sale, auction and settlement dates, and the amount.  A prospectus for several bonds (a tap sale
of two issues, say) is not read: it is returned with an ``error`` so the part says so, not guessed from a different layout.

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
_DATE = r"(\d{1,2}-[A-Za-z]{3}-\d{4})"


def _line(text: str, label: str) -> Optional[str]:
    """What follows a label on its line ("COUPON RATES 12.7560" -> "12.7560"), None if the label is not printed."""
    m = re.search(rf"^\s*{label}\s+(.+?)\s*$", text, flags=re.M | re.I)
    return m.group(1) if m else None


def _day(text: Optional[str]) -> Optional[date]:
    m = re.search(_DATE, text or "")
    return datetime.strptime(m.group(1), "%d-%b-%Y").date() if m else None


def parse_prospectus(text: str) -> dict[str, Any]:
    """The terms of a one-bond prospectus.  Raises ValueError for one that is not a one-bond prospectus or lacks a term."""
    head = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    if not head.upper().startswith("PROSPECTUS"):
        raise ValueError(f"the file does not open as a prospectus (it opens: {head[:60]!r})")
    codes = _CODE.findall(_line(text, r"ISSUE NUMBER\s*\(S\)") or "")
    if len(codes) != 1:
        raise ValueError(f"it lists {len(codes)} bonds; only a prospectus for one bond is read")
    tenor = _line(text, "TENOR") or ""
    years = re.search(r"\(([\d.]+)\s*years", tenor, flags=re.I)
    coupon = re.search(r"[\d.]+", _line(text, r"COUPON RATES?") or "")
    tax = re.search(r"[\d.]+", _line(text, "WITHHOLDING TAX") or "")
    amount = re.search(r"([\d.,]+)\s*(billion|million)", _line(text, "AMOUNT") or "", flags=re.I)
    sale = re.findall(_DATE, _line(text, "PERIOD OF SALE") or "")
    out: dict[str, Any] = {
        "issue": codes[0],
        "kind": "reopening" if "RE-OPEN" in head.upper() else "tap" if "TAP" in head.upper() else "new issue",
        "title": head,
        "years_to_maturity": float(years.group(1)) if years else None,
        "tenor_years": int(m.group(1)) if (m := re.search(r"(\d+)\s*YEAR", head, flags=re.I)) else None,
        "coupon_pct": float(coupon.group(0)) if coupon else None,
        "withholding_tax_pct": float(tax.group(0)) if tax else None,
        "maturity_date": _day(_line(text, "MATURITY DATES?")),
        "sale_start": datetime.strptime(sale[0], "%d-%b-%Y").date() if len(sale) == 2 else None,
        "sale_end": datetime.strptime(sale[1], "%d-%b-%Y").date() if len(sale) == 2 else None,
        "auction_date": _day(_line(text, "AUCTION DATE")),
        "settlement_date": _day(_line(text, "SETTLEMENT DATE")),
        "amount_bn": (float(amount.group(1).replace(",", "")) / (1 if amount.group(2).lower() == "billion" else 1000)
                      if amount else None),
    }
    missing = [k for k in ("years_to_maturity", "coupon_pct", "sale_start", "auction_date", "settlement_date", "amount_bn")
               if out[k] is None]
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
