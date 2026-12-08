"""CBK's daily indicative exchange rate for the US dollar, fetched from centralbank.go.ke.

CBK rebuilt its site (December 2026): the old wpDataTables endpoint (table id 193) is gone.
The new ``/exchange-rates/`` page uses a custom "Forex Exchange rates" WordPress plugin whose
jQuery DataTable POSTs ``forex_get_rates_frontend_table`` to ``admin-ajax.php`` with a nonce
from the page.  Response rows are dicts with ``<strong>``-wrapped values.

The older table on ``/rates/forex-exchange-rates/`` (id 32) and the "historical data" CSV
both stop in January 2024, so they are not used.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Callable, Optional

from cytonn_weekly.common.http import http_get, http_post

SOURCE_NAME = "Central Bank of Kenya, Daily KES Exchange Rates"
AJAX_URL = "https://centralbank.go.ke/wp-admin/admin-ajax.php"
PAGE = "https://centralbank.go.ke/exchange-rates/"
CURRENCY = "US DOLLAR"
ROWS = 520   # about two years of trading days: this year's first rate and last year's first and last

Poster = Callable[[str, dict[str, str]], bytes]

_STRONG = re.compile(r"</?strong>")


def _nonce(get: Optional[Callable[[str], bytes]] = None) -> str:
    """Read the per-page nonce from the exchange-rates page."""
    html = ((get or http_get)(PAGE)).decode("utf-8", errors="replace")
    m = re.search(r'var\s+forexData\s*=\s*\{[^}]*"nonce"\s*:\s*"([^"]+)"', html)
    if not m:
        raise ValueError("CBK's exchange-rates page does not contain a forexData nonce")
    return m.group(1)


def _form(nonce: str, rows: int) -> dict[str, str]:
    form = {
        "draw": "1", "start": "0", "length": str(rows),
        "action": "forex_get_rates_frontend_table",
        "nonce": nonce,
        "order[0][column]": "0", "order[0][dir]": "desc",
        "currency_filter": "USD",
    }
    for n in range(3):
        form[f"columns[{n}][data]"] = str(n)
        form[f"columns[{n}][searchable]"] = "true"
        form[f"columns[{n}][orderable]"] = "true"
    return form


def parse_rates(payload: bytes) -> dict[date, float]:
    """The table's JSON answer -> {day: KSh per USD}.  Rows of any other currency raise."""
    data = json.loads(payload.decode("utf-8"))
    out: dict[date, float] = {}
    for row in data.get("data") or []:
        if isinstance(row, dict):
            currency_raw = row.get("currency_name", "")
            day_raw = row.get("rate_date", "")
            mean_raw = row.get("exchange_rate", "")
        else:
            day_raw, currency_raw, mean_raw = row[0], row[1], row[2]
        currency = _STRONG.sub("", str(currency_raw)).strip().upper()
        if currency != CURRENCY:
            raise ValueError(f"CBK's rate table returned {currency!r} where {CURRENCY!r} was asked for")
        day_str = _STRONG.sub("", str(day_raw)).strip()
        mean_str = _STRONG.sub("", str(mean_raw)).strip()
        out[datetime.strptime(day_str, "%d/%m/%Y").date()] = float(mean_str)
    if not out:
        raise ValueError("CBK's rate table returned no US dollar rows")
    return out


def fetch_usd_rates(post: Optional[Poster] = None, rows: int = ROWS,
                    get: Optional[Callable[[str], bytes]] = None) -> dict[date, float]:
    """Every US dollar rate CBK lists, newest first, back about two years."""
    if post:
        return parse_rates(post(AJAX_URL, _form("", rows)))
    nonce = _nonce(get)
    return parse_rates(http_post(AJAX_URL, _form(nonce, rows)))
