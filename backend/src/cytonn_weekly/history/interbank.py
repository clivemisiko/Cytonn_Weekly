"""CBK's daily interbank rate into the history store: the series behind the interbank rates chart.

Table 3 of each weekly bulletin prints the days of the week and the one before: the number of deals, their value and the average rate.
This reads the bulletins CBK's listing page links and keeps one point a day, as CBK prints it (nothing is worked out).  A bulletin
repeats days the one before it printed; the figure of the LATEST bulletin to print a day is kept and every change is listed as a
revision.  A closed day has no row, so no point.  Since late 2025 CBK heads the rate column "KESONIA (%)" instead of "Average Interbank
Rate (%)"; the bulletin's heading is kept in the point's source_ref ("(kesonia)") so a step between the two can be traced.  A point the
store already holds is never replaced.

``points`` is pure; ``backfill`` reads, and writes only when asked.  Read by ``scripts/backfill_interbank_history.py``, a dry run unless
``--apply``.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Optional, Union
from urllib.parse import quote

from cytonn_weekly.common.formatting import round_half_up
from cytonn_weekly.common.http import http_get
from cytonn_weekly.history import store
from cytonn_weekly.history.importer import CATALOG, DECIMALS
from cytonn_weekly.weekly import cbk_bulletin

RATE = "fi.interbank.rate"
MAX_RATE = Decimal("40")      # a rate above this is a typo in the bulletin, not a rate


def week_ending_of(day: date) -> date:
    """The report week a day belongs to: the Friday on or after it."""
    return day + timedelta(days=(4 - day.weekday()) % 7)


def _ref(url: str, basis: Optional[str]) -> str:
    return f"{url} (kesonia)" if basis == "kesonia" else url


def _spec(day: date, value: Decimal, ref: str) -> dict[str, Any]:
    unit, cadence, section, label, _ = CATALOG[RATE]
    return {"key": RATE, "unit": unit, "section": section, "cadence": cadence, "label": label, "as_of": day.isoformat(),
            "week_ending": week_ending_of(day).isoformat(), "value": format(value.normalize(), "f"), "origin": "fetched",
            "source_kind": "source", "source_ref": ref, "confirmed_by": store.FETCHED}


def points(bulletins: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """The store points for the parsed bulletins ({"issue_date", "url", "basis", "interbank": [{date, kesonia, ...}], "error"}), the reasons
    for any bulletin left out and the revisions found.  Bulletins are read oldest first; the latest one printing a day wins."""
    kept: dict[date, dict[str, Any]] = {}
    left_out: list[str] = []
    revisions: list[str] = []
    for bulletin in sorted(bulletins, key=lambda b: b["issue_date"]):
        if bulletin.get("error") or not bulletin.get("interbank"):
            left_out.append(f"{bulletin['issue_date']}: {bulletin.get('error') or 'Table 3 holds no daily rates'}")
            continue
        ref = _ref(bulletin["url"], bulletin.get("basis"))
        for row in bulletin["interbank"]:
            if row.get("kesonia") is None:
                left_out.append(f"{row['date'].isoformat()}: no rate in the bulletin of {bulletin['issue_date']}")
                continue
            value = round_half_up(Decimal(repr(row["kesonia"])), DECIMALS)
            if not Decimal(0) < value <= MAX_RATE:
                left_out.append(f"{row['date'].isoformat()}: rate {format(value.normalize(), 'f')} in the bulletin of {bulletin['issue_date']} "
                                "is not a plausible interbank rate and is not used")
                continue
            first = kept.get(row["date"])
            if first is not None and Decimal(first["value"]) != value:
                revisions.append(f"{row['date'].isoformat()}: {first['value']} replaced by {format(value.normalize(), 'f')} printed in "
                                 f"the bulletin of {bulletin['issue_date']}")
            if first is None or Decimal(first["value"]) != value:
                kept[row["date"]] = _spec(row["date"], value, ref)
    return sorted(kept.values(), key=lambda i: i["as_of"]), left_out, revisions


def top_up(db_path: Optional[Union[Path, str]], bulletins: list[dict[str, Any]]) -> dict[str, Any]:
    """Add the daily rates the parsed bulletins print that the store does not hold yet.  A day the store already has is never replaced."""
    items, left_out, revisions = points(bulletins)
    written = dict(Counter(status for _, status in store.record_many(db_path, items, only_new=True))) if items else {}
    return {"points": len(items), "written": written, "left_out": left_out, "revisions": revisions}


def read_bulletins(start: date, end: date, get: Callable[[str], bytes] = http_get) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Every bulletin CBK's listing links with an issue date in ``start``..``end``, parsed for Table 3, and what the listing holds."""
    listing = get(cbk_bulletin.LISTING).decode("utf-8", errors="replace")
    links = [(cbk_bulletin.link_date(h), h) for h in cbk_bulletin._LINK.findall(listing)]
    dated = sorted({d for d, _ in links if d})
    info = {"links": len(links), "undated": sum(1 for d, _ in links if d is None),
            "listing_first": dated[0].isoformat() if dated else None, "listing_last": dated[-1].isoformat() if dated else None}
    found: list[dict[str, Any]] = []
    for issued, href in sorted({(d, h) for d, h in links if d and start <= d <= end}):
        url = cbk_bulletin.CBK + quote(href, safe="/")
        entry: dict[str, Any] = {"issue_date": issued.isoformat(), "url": url, "interbank": [], "basis": None, "error": None}
        try:
            parsed = cbk_bulletin.parse_bulletin(get(url))
            entry["interbank"] = parsed.interbank
            entry["basis"] = parsed.interbank_basis
            entry["error"] = parsed.unavailable.get("Table 3") if not parsed.interbank else None
        except Exception as exc:  # noqa: BLE001 - one unreadable bulletin is a reason in the report, never a failed backfill
            entry["error"] = f"{type(exc).__name__}: {exc}"
        found.append(entry)
    return found, info


def backfill(db_path: Optional[Union[Path, str]], start: date, end: date, get: Callable[[str], bytes] = http_get,
             apply: bool = False) -> dict[str, Any]:
    """Read the bulletins issued from ``start`` to ``end`` and, with ``apply``, add the points the store does not hold."""
    found, info = read_bulletins(start, end, get)
    items, left_out, revisions = points(found)
    days = [i["as_of"] for i in items]
    report: dict[str, Any] = {
        **info, "bulletins": len(found), "readable": sum(1 for b in found if b["interbank"]), "first": days[0] if days else None,
        "last": days[-1] if days else None, "points": len(items), "left_out": left_out, "revisions": revisions,
        "bases": dict(Counter(b["basis"] for b in found if b["interbank"])), "written": None,
    }
    if apply and items:
        report["written"] = dict(Counter(status for _, status in store.record_many(db_path, items, only_new=True)))
    return report
