"""CBK's foreign exchange reserves into the history store: the series behind the import cover chart.

Table 2 of each weekly bulletin prints five Thursdays: the reserves in USD million and in months of import cover.  This reads the
bulletins CBK's listing page links and keeps one point a Thursday and figure, as CBK prints them (nothing is worked out).  Each
bulletin repeats four dates the one before it printed; the figure of the LATEST bulletin to print a date is the one kept (CBK revises a figure by printing it again), and
every change is listed as a revision.  A point the store already
holds is never replaced.

``points`` is pure (parsed bulletins in, points and the reasons for anything left out out); ``backfill`` reads, and writes only when
asked.  Read by ``scripts/backfill_reserves_history.py``, a dry run unless ``--apply``.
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

USD_MN, MONTHS = "fi.reserves.usd_mn", "fi.reserves.months"
MAX_MONTHS = Decimal("20")
FIELDS = ((USD_MN, "usd_mn"), (MONTHS, "months"))


def week_ending_of(day: date) -> date:
    """The report week a reserves date belongs to: the Friday on or after it (the Thursdays CBK prints belong to the bulletin of the next day)."""
    return day + timedelta(days=(4 - day.weekday()) % 7)


def _ref(url: str, basis: Optional[str]) -> str:
    """Where a point came from; an older bulletin that titles its Table 2 "Usable" or "Official" says so, so a step between bases can be traced."""
    return f"{url} ({basis} reserves)" if basis in ("usable", "official") else url


def _spec(key: str, day: date, value: Decimal, url: str) -> dict[str, Any]:
    unit, cadence, section, label, _ = CATALOG[key]
    return {"key": key, "unit": unit, "section": section, "cadence": cadence, "label": label, "as_of": day.isoformat(),
            "week_ending": week_ending_of(day).isoformat(), "value": format(value.normalize(), "f"), "origin": "fetched",
            "source_kind": "source", "source_ref": url, "confirmed_by": store.FETCHED}


def points(bulletins: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """The store points for the parsed bulletins ({"issue_date", "url", "reserves": [{date, usd_mn, months}], "error"}), the reasons for any
    bulletin left out, and the revisions found.  Bulletins are read oldest first and the figure of the latest bulletin printing a date is kept."""
    kept: dict[tuple[str, date], dict[str, Any]] = {}
    left_out: list[str] = []
    revisions: list[str] = []
    for bulletin in sorted(bulletins, key=lambda b: b["issue_date"]):
        if bulletin.get("error") or not bulletin.get("reserves"):
            left_out.append(f"{bulletin['issue_date']}: {bulletin.get('error') or 'Table 2 holds no reserves'}")
            continue
        for row in bulletin["reserves"]:
            for key, field in FIELDS:
                if row.get(field) is None:
                    left_out.append(f"{row['date'].isoformat()}: no {field} in the bulletin of {bulletin['issue_date']}")
                    continue
                value = round_half_up(Decimal(repr(row[field])), DECIMALS)
                if field == "months" and value > MAX_MONTHS:   # a typo in one bulletin ("4.1" printed as "41"), never plotted
                    left_out.append(f"{row['date'].isoformat()}: months {format(value.normalize(), 'f')} in the bulletin of "
                                    f"{bulletin['issue_date']} is not a plausible import cover and is not used")
                    continue
                first = kept.get((key, row["date"]))
                ref = _ref(bulletin["url"], bulletin.get("basis"))
                if first is None:
                    kept[(key, row["date"])] = _spec(key, row["date"], value, ref)
                elif Decimal(first["value"]) != value:
                    # CBK reprints a date's figure when it revises it (the import cover was recomputed in April 2025): the later bulletin wins
                    revisions.append(f"{row['date'].isoformat()} {field}: {first['value']} replaced by {format(value.normalize(), 'f')} "
                                     f"printed in the bulletin of {bulletin['issue_date']}")
                    kept[(key, row["date"])] = _spec(key, row["date"], value, ref)
    return sorted(kept.values(), key=lambda i: (i["key"], i["as_of"])), left_out, revisions


def top_up(db_path: Optional[Union[Path, str]], bulletins: list[dict[str, Any]]) -> dict[str, Any]:
    """Add the reserves the parsed bulletins print that the store does not hold yet, so each week's draft finds this week's Thursday in the
    store.  A figure the store already has for that date is never replaced.  Returns the points read, how many were added or left
    as they were, and the reasons for anything left out."""
    items, left_out, revisions = points(bulletins)
    written = dict(Counter(status for _, status in store.record_many(db_path, items, only_new=True))) if items else {}
    return {"points": len(items), "written": written, "left_out": left_out, "revisions": revisions}


def read_bulletins(start: date, end: date, get: Callable[[str], bytes] = http_get) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Every bulletin CBK's listing links with an issue date in ``start``..``end``, parsed for Table 2, and what the listing holds
    (the number of links, their first and last dates: a listing that does not reach ``start`` is said, not guessed)."""
    listing = get(cbk_bulletin.LISTING).decode("utf-8", errors="replace")
    links = [(cbk_bulletin.link_date(h), h) for h in cbk_bulletin._LINK.findall(listing)]
    dated = sorted({d for d, _ in links if d})
    info = {"links": len(links), "undated": sum(1 for d, _ in links if d is None),
            "listing_first": dated[0].isoformat() if dated else None, "listing_last": dated[-1].isoformat() if dated else None}
    found: list[dict[str, Any]] = []
    for issued, href in sorted({(d, h) for d, h in links if d and start <= d <= end}):
        url = cbk_bulletin.CBK + quote(href, safe="/")
        entry: dict[str, Any] = {"issue_date": issued.isoformat(), "url": url, "reserves": [], "error": None}
        try:
            parsed = cbk_bulletin.parse_bulletin(get(url))
            entry["reserves"] = parsed.reserves
            entry["basis"] = parsed.reserves_basis
            entry["error"] = parsed.unavailable.get("Table 2") if not parsed.reserves else None
        except Exception as exc:  # noqa: BLE001 - one unreadable bulletin is a reason in the report, never a failed backfill
            entry["error"] = f"{type(exc).__name__}: {exc}"
        found.append(entry)
    return found, info


def backfill(db_path: Optional[Union[Path, str]], start: date, end: date, get: Callable[[str], bytes] = http_get,
             apply: bool = False) -> dict[str, Any]:
    """Read the bulletins issued from ``start`` to ``end`` and, with ``apply``, add the points the store does not hold."""
    found, info = read_bulletins(start, end, get)
    items, left_out, revisions = points(found)
    thursdays = sorted({i["as_of"] for i in items if i["key"] == USD_MN})
    report: dict[str, Any] = {
        **info, "bulletins": len(found), "readable": sum(1 for b in found if b["reserves"]), "first": thursdays[0] if thursdays else None,
        "last": thursdays[-1] if thursdays else None, "points": dict(Counter(i["key"] for i in items)), "left_out": left_out,
        "revisions": revisions, "written": None,
    }
    if apply and items:
        report["written"] = dict(Counter(status for _, status in store.record_many(db_path, items, only_new=True)))
    return report
