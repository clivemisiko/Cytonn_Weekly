from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from typing import Callable, Optional

from cytonn_weekly.common.http import http_get, http_post

SOURCE_NAME = "Central Bank of Kenya, diaspora remittances"
PAGE = "https://centralbank.go.ke/statistics/diaspora-remittances/"
AJAX_URL = "https://centralbank.go.ke/wp-admin/admin-ajax.php"
POST_ID = "15312"
TOTAL = "Total Remittances (USD '000)"   # the unit is part of the header: a page that changes it is refused, not converted

_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
_CELL = re.compile(r"<t[hd][^>]*>(.*?)</t[hd]>", re.S)


def _text(cell: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", "", cell).replace("&#039;", "'").replace("&amp;", "&").split())


def _nonce(get: Optional[Callable[[str], bytes]] = None) -> str:
    html = ((get or http_get)(PAGE)).decode("utf-8", errors="replace")
    m = re.search(r'[Ss]tatisticsServerSide\s*=\s*\{[^}]*"nonce"\s*:\s*"([^"]+)"', html)
    if not m:
        raise ValueError("CBK's diaspora remittances page does not contain a StatisticsServerSide nonce")
    return m.group(1)


_MONTH_NAMES = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}


def parse_months_ajax(payload: bytes) -> dict[str, tuple[Decimal, Decimal]]:
    """The statistics_datatable JSON -> {"2026-08": (North America, total), ...}, both in USD thousands."""
    data = json.loads(payload.decode("utf-8"))
    out: dict[str, tuple[Decimal, Decimal]] = {}
    for row in data.get("data") or []:
        year_s, month_s, north_america_s = str(row[0]).strip(), str(row[1]).strip(), str(row[2]).strip()
        total_s = str(row[5]).strip()
        year = int(year_s)
        month_num = _MONTH_NAMES.get(month_s.lower())
        if month_num is None:
            month_num = int(month_s)
        na = Decimal(north_america_s.replace(",", ""))
        total = Decimal(total_s.replace(",", ""))
        out[f"{year:04d}-{month_num:02d}"] = (na, total)
    if not out:
        raise ValueError("CBK's diaspora remittances page has no months")
    return out


def parse_months(html: str) -> dict[str, tuple[Decimal, Decimal]]:
    """The page's static HTML table -> {"2026-08": (North America, total), ...}, both in USD thousands as CBK prints them."""
    try:
        head = html[html.index("<thead"):html.index("</thead>")]
        columns = [_text(c) for c in _CELL.findall(_ROW.search(head).group(1))]
        at = {name: columns.index(name) for name in ("Year", "Month", "North America", TOTAL)}
        body = html[html.index("<tbody"):html.index("</tbody>")]
        out: dict[str, tuple[Decimal, Decimal]] = {}
        for row in _ROW.findall(body):
            cells = [_text(c) for c in _CELL.findall(row)]
            money = [Decimal(cells[at[k]].replace(",", "")) for k in ("North America", TOTAL)]
            out[f"{int(cells[at['Year']]):04d}-{int(cells[at['Month']]):02d}"] = (money[0], money[1])
    except (ValueError, AttributeError, IndexError, InvalidOperation):
        raise ValueError("CBK's diaspora remittances page is not in the shape this tool reads") from None
    if not out:
        raise ValueError("CBK's diaspora remittances page has no months")
    return out


def _remittances_form(nonce: str) -> dict[str, str]:
    form = {
        "draw": "1", "start": "0", "length": "500",
        "action": "statistics_datatable",
        "nonce": nonce,
        "post_id": POST_ID,
        "order[0][column]": "0", "order[0][dir]": "asc",
    }
    for n in range(6):
        form[f"columns[{n}][data]"] = str(n)
        form[f"columns[{n}][searchable]"] = "true"
        form[f"columns[{n}][orderable]"] = "true"
    return form


def fetch_months(get: Optional[Callable[[str], bytes]] = None,
                 post: Optional[Callable[[str, dict[str, str]], bytes]] = None) -> tuple[dict[str, tuple[Decimal, Decimal]], str]:
    """Every month CBK lists, and the sha256 of the payload they were read from."""
    if post:
        body = post(AJAX_URL, _remittances_form(""))
        return parse_months_ajax(body), hashlib.sha256(body).hexdigest()
    nonce = _nonce(get)
    body = http_post(AJAX_URL, _remittances_form(nonce))
    return parse_months_ajax(body), hashlib.sha256(body).hexdigest()
