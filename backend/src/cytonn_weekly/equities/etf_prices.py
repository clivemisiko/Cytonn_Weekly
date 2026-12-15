from __future__ import annotations

import csv
import io
from datetime import date
from typing import Any, Callable

from cytonn_weekly.common.http import http_get

# The fund manager publishes both figures after every trading day, the VWAP as NSE's own price list prints it.
SOURCE_NAME = "Tradiam Asset Managers, WSA Banking Index ETF daily prices"
PAGE = "https://tradiam.africa/etfs/nav/wsa-banking-index-etf/"
CSV_URL = f"{PAGE}?format=csv&period=all"
ISIN = "KE9940002216"


def parse_prices(payload: bytes) -> dict[date, dict[str, float]]:
    """{day: {"nav", "vwap"}} from the manager's CSV, oldest first.  ValueError when it is not that file."""
    reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig")))
    if not {"date", "isin", "nav_per_unit", "vwap"} <= set(reader.fieldnames or []):
        raise ValueError("the price file does not have the date, isin, nav_per_unit and vwap columns")
    out: dict[date, dict[str, Any]] = {}
    for row in reader:
        if row["isin"] != ISIN or not row["nav_per_unit"] or not row["vwap"]:
            continue   # a day with no trade has no VWAP, so no premium
        nav, vwap = float(row["nav_per_unit"]), float(row["vwap"])
        if nav <= 0 or vwap <= 0:
            raise ValueError(f"the price file has a figure that is not above zero on {row['date']}")
        out[date.fromisoformat(row["date"])] = {"nav": nav, "vwap": vwap}
    return dict(sorted(out.items()))


def fetch_prices(get: Callable[[str], bytes] = http_get) -> dict[date, dict[str, float]]:
    return parse_prices(get(CSV_URL))
