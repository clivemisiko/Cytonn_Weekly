"""A chart drawn from the history store: its block (metadata only), its review items and its files.

It is the store-backed twin of charts/block.py and plugs into the same machinery: the block has the same
``kind``, ``status`` (``drawn`` or ``not_drawn``), ``checks``, ``png_sha256`` and ``series_sha256``, so the review's
counts and flags (``chart_flags``, ``chart_counts``), the team's-own-chart choice (``set_team_chart``), the chart files
(charts/store.py) and the Word export work on it unchanged.  What differs is what it rests on: CBK's T-bill results
read into the history store, not an analyst workbook, so there is no AVERAGE cell and no figure the draft quotes to
compare with.  The block says so (``origin`` is ``"store"``) and the review items say where the history comes from.

A drawn chart becomes three review items: the freshness of the newest point, the points of the series (gaps and lines
that do not share their dates are listed, never repaired) and where the plotted history comes from.  A chart that is not
drawn becomes one flagged item for its defects, and one for its freshness when that is what stopped it (the shared
``chart_parts``).  A week with no auction (a holiday) is a stale newest point, so the chart is not drawn and the analyst
uses the team's own chart; that is the existing, deliberate behaviour for a chart the tool cannot stand behind.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Optional, Union

from cytonn_weekly.charts.block import (
    AVERAGE, DEFECTS, FRESHNESS, POINT, SERIES_DEFECT_FLAG, SOURCE, STALE_FLAG, Part, _flag,
)
from cytonn_weekly.charts.store import sha256
from cytonn_weekly.charts.store_series import STORE_SPECS, StoreSeries, StoreSpec, read_store_series
from cytonn_weekly.common.formatting import PCT, fmt_value
from cytonn_weekly.common.run_events import PART_SKIPPED, PIECE_FINISHED, PIECE_STARTED, Observer, emit, fetch_source
from cytonn_weekly.review.model import CLEAN, NOT_AUTO_VERIFIED

ORIGIN = "store"
SOURCE_NAME = "CBK T-bill results (history store)"
PROVENANCE = "from CBK's T-bill results kept in the history store, not verified"
NOT_DRAWN = "The chart is not drawn: the tool's picture is left out and the Word file keeps the placeholder for the team's own chart."
SOURCE_LINE = f"{PROVENANCE[0].upper()}{PROVENANCE[1:]}."      # under the picture in the Word file, its own paragraph


def _fmt(spec: StoreSpec, value: Any) -> str:
    return fmt_value(value, PCT, spec.decimals)


def series_file(series: StoreSeries) -> bytes:
    """Every point plotted, with the results file it came from, and every defect: what the chart was drawn from."""
    return json.dumps({
        "chart_id": series.spec.id, "week_ending": series.week_ending.isoformat(), "origin": ORIGIN, "key": series.spec.key,
        "unit": series.spec.unit,
        "lines": [{"subject": line.subject,
                   "points": [[p.day.isoformat(), str(p.value), p.source, _fmt(series.spec, p.value)] for p in line.points]}
                  for line in series.lines],
        "defects": [asdict(d) for d in series.defects],
    }, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _lines(series: StoreSeries) -> list[dict[str, Any]]:
    out = []
    for line in series.lines:
        latest = line.latest
        out.append({"subject": line.subject, "points": len(line.points),
                    "first": line.points[0].day.isoformat() if line.points else None,
                    "last": latest.day.isoformat() if latest else None,
                    "latest": {"display": _fmt(series.spec, latest.value), "value": str(latest.value), "source": latest.source} if latest else None})
    return out


def _alt(series: StoreSeries) -> str:
    from cytonn_weekly.charts.draw_lines import alt_text   # matplotlib loads only when a chart is drawn
    return alt_text(series)


def store_chart_block(series: StoreSeries, png: Optional[bytes], series_json: Optional[bytes]) -> dict[str, Any]:
    spec, bid = series.spec, f"chart_{series.spec.id}"
    subject = lambda key: f"{bid}#{key}"   # noqa: E731
    drawn = series.drawn and png is not None

    checks: dict[str, list[dict[str, Any]]] = {POINT: [], AVERAGE: [], FRESHNESS: [], DEFECTS: []}
    for d in series.defects:
        if d.kind == "stale":
            checks[FRESHNESS].append(_flag(STALE_FLAG, subject(FRESHNESS), d.message))
        else:
            text = d.message + (" This stops the chart from being drawn." if d.blocking else "")
            checks[DEFECTS].append(_flag(SERIES_DEFECT_FLAG, subject(DEFECTS), text))
    lines = _lines(series)
    firsts = [l["first"] for l in lines if l["first"]]
    lasts = [l["last"] for l in lines if l["last"]]
    if not drawn:
        checks[DEFECTS].append(_flag(SERIES_DEFECT_FLAG, subject(DEFECTS), NOT_DRAWN))

    return {
        "kind": "chart", "id": bid, "chart_id": spec.id, "title": spec.title, "caption": spec.caption,
        "status": "drawn" if drawn else "not_drawn", "unit": spec.unit, "origin": ORIGIN,
        "reason": None, "unblock": None,
        "source": {"origin": ORIGIN, "name": SOURCE_NAME, "key": spec.key, "provenance": PROVENANCE, "line": SOURCE_LINE},
        "points": sum(l["points"] for l in lines),
        "window": {"years": spec.window_years, "first": min(firsts), "last": max(lasts),
                   "points": max(l["points"] for l in lines)} if firsts else None,
        "newest_date": max(lasts) if lasts else None,
        "lines": lines,
        "last_value": None, "average": None, "stated": None,
        "png_sha256": sha256(png) if drawn else None,
        "series_sha256": sha256(series_json) if drawn and series_json else None,
        "alt": _alt(series) if drawn else None,
        "defects": [asdict(d) | {"cells": list(d.cells)} for d in series.defects],
        "checks": checks,
    }


def store_parts(b: dict[str, Any]) -> list[Part]:
    """The review items of a drawn store chart, each with the status it has when no flag points at it."""
    title = b["title"]
    ends = "; ".join(f"{l['subject']} {l['latest']['display']} on {l['last']}" for l in b["lines"] if l["latest"])
    return [
        Part(FRESHNESS, f"{title}: newest point dated {b['newest_date']}", CLEAN, None),
        Part(DEFECTS, f"{title}: points of the series", CLEAN, None),
        Part(SOURCE, f"{title}: where the plotted history comes from", NOT_AUTO_VERIFIED,
             f"{PROVENANCE[0].upper()}{PROVENANCE[1:]}. Each point is the average yield CBK printed in its results for one auction, "
             f"read by the tool and kept in the history store; the file each point came from is in the series file. Plotted: "
             f"{b['window']['points']} points a line, {b['window']['first']} to {b['window']['last']}. Latest: {ends}. "
             "No second source checks the history, and the chart's figures are not compared with the draft."),
    ]


def store_chart_blocks(db_path: Optional[Union[Path, str]], week_ending: date, on_event: Optional[Observer] = None,
                       specs: Iterable[StoreSpec] = STORE_SPECS.values()) -> tuple[list[dict[str, Any]], dict[str, dict[str, bytes]]]:
    """Each store chart's block, and the files of the drawn ones ({chart_id: {"png", "json"}})."""
    from cytonn_weekly.charts.draw_lines import render_png      # matplotlib loads only when a chart is drawn

    blocks: list[dict[str, Any]] = []
    files: dict[str, dict[str, bytes]] = {}
    for spec in specs:
        emit(on_event, PIECE_STARTED, spec.title)
        series = fetch_source(on_event, f"{SOURCE_NAME}, {spec.key}", read_store_series, db_path, spec, week_ending)
        png = render_png(series) if series.drawn else None
        series_json = series_file(series) if png else None
        blocks.append(store_chart_block(series, png, series_json))
        if png:
            files[spec.id] = {"png": png, "json": series_json}
            emit(on_event, PIECE_FINISHED, spec.title, detail="drawn")
        else:
            stop = next(d.message for d in series.defects if d.blocking)
            emit(on_event, PART_SKIPPED, spec.title, detail=f"Not drawn: {stop}")
    return blocks, files
