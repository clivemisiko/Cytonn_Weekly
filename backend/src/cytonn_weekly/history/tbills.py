"""CBK's T-bill results into the history store: the series behind the T-bill charts.

One point per auction and tenor for the average yield and the subscription rate, as CBK prints them (a percentage,
subject "91-day", "182-day" or "364-day").  The points are read from the results PDFs the tool already parses
(``fixed_income/cbk_auctions.py``); no model is involved and nothing is worked out beyond the subscription rate
the parser already gives (bids as a % of the offer).  Each point holds the PDF's address as its source and is
written ``only_new``: a figure the store already holds for that series and date is never replaced.

``points`` is pure (auctions in, points and the reasons for anything left out out); ``backfill`` reads, and writes
only when asked.  Read by ``scripts/backfill_tbill_history.py``, a dry run unless ``--apply``.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Optional, Union

from cytonn_weekly.common.formatting import round_half_up
from cytonn_weekly.common.http import http_get
from cytonn_weekly.fixed_income import cbk_auctions
from cytonn_weekly.history import store
from cytonn_weekly.history.importer import CATALOG, DECIMALS

YIELD, SUBSCRIPTION = "fi.tbill.yield", "fi.tbill.subscription"
FIELDS = ((YIELD, "avg_rate_pct"), (SUBSCRIPTION, "subscription_pct"))


def week_ending_of(value_date: date) -> date:
    """The report week an auction belongs to: the Friday before its value date.  The weekly report counts an auction in the week
    whose value-date window (the Saturday after the Friday to the Friday after) holds it (``Week.value_date_window``)."""
    back = (value_date.weekday() - 4) % 7
    return value_date - timedelta(days=back or 7)


def _spec(key: str, tenor: str, value_date: date, value: Decimal, url: str) -> dict[str, Any]:
    unit, cadence, section, label, _ = CATALOG[key]
    return {"key": key, "subject": tenor, "unit": unit, "section": section, "cadence": cadence, "label": label,
            "as_of": value_date.isoformat(), "week_ending": week_ending_of(value_date).isoformat(),
            "value": format(value.normalize(), "f"), "origin": "fetched", "source_kind": "source", "source_ref": url,
            "confirmed_by": store.FETCHED}


def points(auctions: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """The store points for the parsed auctions (``fetch_period_tbills``), and one reason for each auction or figure left out.

    An auction whose PDF could not be read gives no points.  A tenor whose figure is missing gives none for that figure; the
    other figures of the auction stay.  Reasons name the value date and tenor, never a figure."""
    items: list[dict[str, Any]] = []
    left_out: list[str] = []
    for auction in auctions:
        when = date.fromisoformat(auction["value_date"])
        if auction.get("error"):
            left_out.append(f"{when.isoformat()}: the results file could not be read ({auction['error']})")
            continue
        for row in auction.get("rows") or []:
            for key, field in FIELDS:
                number = row.get(field)
                if number is None:
                    left_out.append(f"{when.isoformat()} {row['tenor']}: no {field} in the results file")
                    continue
                items.append(_spec(key, row["tenor"], when, round_half_up(Decimal(repr(number)), DECIMALS), auction["url"]))
    return items, left_out


def top_up(db_path: Optional[Union[Path, str]], auctions: list[dict[str, Any]]) -> dict[str, Any]:
    """Add the points of the parsed auctions (``fetch_period_tbills``) the store does not hold yet, so each week's draft finds this
    week's auction in the store.  A figure the store already has for that series and date is never replaced.  Returns the number of
    points read, how many were added, unchanged or superseded, and the reasons for anything left out."""
    items, left_out = points(auctions)
    written = dict(Counter(status for _, status in store.record_many(db_path, items, only_new=True))) if items else {}
    return {"points": len(items), "written": written, "left_out": left_out}


def backfill(db_path: Optional[Union[Path, str]], start: date, end: date, get: Callable[[str], bytes] = http_get,
             apply: bool = False) -> dict[str, Any]:
    """Read every T-bill result with a value date in ``start``..``end`` (dotted dates included) and, with ``apply``, add the points
    the store does not hold.  Returns counts, the first and last value dates and the reasons: no figure."""
    found = cbk_auctions.fetch_period_tbills(start, end, get=get, dotted=True)["auctions"]
    items, left_out = points(found)
    dates = sorted(a["value_date"] for a in found if not a.get("error"))
    report: dict[str, Any] = {
        "auctions": len(found), "readable": len(dates), "first": dates[0] if dates else None, "last": dates[-1] if dates else None,
        "points": dict(Counter(i["key"] for i in items)), "left_out": left_out, "written": None,
    }
    if apply and items:
        results = store.record_many(db_path, items, only_new=True)
        report["written"] = dict(Counter(status for _, status in results))
    return report
