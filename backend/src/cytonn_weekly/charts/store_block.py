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
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Optional, Union

from cytonn_weekly.charts.block import (
    AVERAGE, DEFECTS, FRESHNESS, POINT, SERIES_DEFECT_FLAG, SOURCE, STALE_FLAG, Part, _flag,
)
from cytonn_weekly.charts.store import sha256
from cytonn_weekly.charts.store_series import (
    IMPORT_COVER, INTERBANK, TBILL_GROWTH, TBILL_SUBSCRIPTION, TBILL_YIELDS, MonthBar, StoreSeries, StoreSpec, YearBar, monthly_changes,
    read_store_series, yearly_averages,
)
from cytonn_weekly.common.formatting import PCT, fmt_value, round_half_up
from cytonn_weekly.common.run_events import PART_SKIPPED, PIECE_FINISHED, PIECE_STARTED, Observer, emit, fetch_source
from cytonn_weekly.review.model import CLEAN, NOT_AUTO_VERIFIED

ORIGIN = "store"
def source_of(spec: StoreSpec) -> dict[str, str]:
    """How the review names a chart's source: its name, the provenance sentence, the line under the picture in the Word file (its own
    paragraph, so the editor can delete it) and what one point is."""
    provenance = f"from {spec.source} kept in the history store, not verified"
    return {"name": f"{spec.source} (history store)", "provenance": provenance, "line": f"{provenance[0].upper()}{provenance[1:]}.",
            "export_line": f"Source: {spec.export_source}",
            "what": spec.what}


SOURCE_NAME, PROVENANCE = source_of(TBILL_YIELDS)["name"], source_of(TBILL_YIELDS)["provenance"]
NOT_DRAWN = "The chart is not drawn: the tool's picture is left out and the Word file keeps the placeholder for the team's own chart."
DRAWN = (TBILL_GROWTH, TBILL_YIELDS, TBILL_SUBSCRIPTION, INTERBANK, IMPORT_COVER)     # the store charts the Fixed Income section draws, in the order the issue prints them
BARS_RULE = ("Each bar is the average yield of the month's 91-day auctions, grouped by value date, less the previous month's, "
             "in basis points; the last bar is the month so far. Worked out by the tool from the stored points. Checked against the "
             "published chart in issue id 901 on cytonnreport.com: 11 of 13 bars matched to the printed decimal; August and "
             "September 2026 differed by 0.3 and 0.2 bps.")
GROUPS_RULE = ("Each bar is the average of the year's monthly averages of the subscription rate, a month's average being over the auctions whose "
               "value date falls in it; the last year is the year so far. Worked out by the tool from the stored points. Checked against "
               "the published chart in Cytonn Weekly #46.2026: the 2025 bars for the 91-day and 182-day papers matched to the printed decimal. "
               "The bars that differ from the published chart (2023, the 364-day bar for 2025 and the 2026 YTD bars, by 0.2 to 1.4 points) "
               "are put down by Ryan (2 Dec 2026) to errors in the team's older data.")
SOURCE_LINE = source_of(TBILL_YIELDS)["line"]


def _fmt(spec: StoreSpec, subject: str, value: Any) -> str:
    """A point as the chart prints it: a percentage for the T-bill charts; for the reserves chart the months to one decimal and the
    reserves in USD million with thousands separators (the bulletin's own form)."""
    if spec.chart == "dual_axis":
        return f"{round_half_up(value, 1):.1f}" if subject == spec.subjects[0] else f"{round_half_up(value, 0):,.0f}"
    return fmt_value(value, PCT, spec.decimals)


def series_file(series: StoreSeries) -> bytes:
    """Every point plotted, with the results file it came from, and every defect: what the chart was drawn from."""
    return json.dumps({
        "chart_id": series.spec.id, "week_ending": series.week_ending.isoformat(), "origin": ORIGIN, "key": series.spec.key,
        "unit": series.spec.unit,
        "lines": [{"subject": line.subject,
                   "points": [[p.day.isoformat(), str(p.value), p.source, _fmt(series.spec, line.subject, p.value)] for p in line.points]}
                  for line in series.lines],
        "defects": [asdict(d) for d in series.defects],
        "bars": [_bar(b) for b in monthly_changes(series)[0]] if series.spec.chart == "monthly_change" else [],
        "groups": [_group(g) for g in yearly_averages(series)[0]] if series.spec.chart == "yearly_bars" else [],
    }, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _bar(b: MonthBar) -> dict[str, Any]:
    from cytonn_weekly.charts.draw_bars import bps_label    # matplotlib loads only when a chart is drawn
    return {"month": b.month.isoformat(), "label": b.label, "bps": str(b.bps), "display": bps_label(b.bps),
            "average": str(b.average), "previous": str(b.previous), "count": b.count, "to_date": b.to_date}


def _group(g: YearBar) -> dict[str, Any]:
    from cytonn_weekly.charts.draw_groups import label     # matplotlib loads only when a chart is drawn
    return {"year": g.year, "label": g.label, "to_date": g.to_date,
            "bars": [{"subject": s, "value": str(v), "display": label(v), "months": n} for s, v, n in g.averages]}


def with_bars(series: StoreSeries) -> StoreSeries:
    """A monthly-change or yearly-bars series with the defects of its bars added (a month, or a whole year, with no point blocks a
    monthly-change chart; a tenor with no point in a year blocks a yearly one); others as they are."""
    if not series.drawn:
        return series
    if series.spec.chart == "monthly_change":
        return replace(series, defects=series.defects + monthly_changes(series)[1])
    if series.spec.chart == "yearly_bars":
        return replace(series, defects=series.defects + yearly_averages(series)[1])
    return series


def _drawer(spec: StoreSpec):
    from cytonn_weekly.charts import draw_bars, draw_dual, draw_lines   # matplotlib loads only when a chart is drawn
    from cytonn_weekly.charts import draw_daily, draw_groups
    return {"monthly_change": draw_bars, "dual_axis": draw_dual, "yearly_bars": draw_groups, "daily_line": draw_daily}.get(spec.chart, draw_lines)



def _lines(series: StoreSeries) -> list[dict[str, Any]]:
    out = []
    for line in series.lines:
        latest = line.latest
        out.append({"subject": line.subject, "points": len(line.points),
                    "first": line.points[0].day.isoformat() if line.points else None,
                    "last": latest.day.isoformat() if latest else None,
                    "latest": {"display": _fmt(series.spec, line.subject, latest.value), "value": str(latest.value), "source": latest.source} if latest else None})
    return out


def _alt(series: StoreSeries) -> str:
    return _drawer(series.spec).alt_text(series)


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
        "source": {"origin": ORIGIN, "key": spec.key, **source_of(spec)},
        "points": sum(l["points"] for l in lines),
        "window": {"years": spec.window_years, "first": min(firsts), "last": max(lasts),
                   "points": max(l["points"] for l in lines)} if firsts else None,
        "newest_date": max(lasts) if lasts else None,
        "lines": lines,
        "bars": [_bar(b) for b in monthly_changes(series)[0]] if drawn and spec.chart == "monthly_change" else [],
        "groups": [_group(g) for g in yearly_averages(series)[0]] if drawn and spec.chart == "yearly_bars" else [],
        "last_value": None, "average": None, "stated": None,
        "png_sha256": sha256(png) if drawn else None,
        "series_sha256": sha256(series_json) if drawn and series_json else None,
        "alt": _alt(series) if drawn else None,
        "defects": [asdict(d) | {"cells": list(d.cells)} for d in series.defects],
        "checks": checks,
    }


def store_parts(b: dict[str, Any]) -> list[Part]:
    """The review items of a drawn store chart, each with the status it has when no flag points at it."""
    if b["chart_id"] == "money_market":      # drawn from the paragraph's own figures (charts/mmf_block.py)
        from cytonn_weekly.charts.mmf_block import parts
        return parts(b)
    if b["chart_id"] == "cbr":      # drawn from the workbook's sheet and this week's MPC release (charts/cbr_chart.py)
        from cytonn_weekly.charts.cbr_chart import parts
        return parts(b)
    title, src = b["title"], b["source"]
    ends = "; ".join(f"{l['subject']} {l['latest']['display']} on {l['last']}" for l in b["lines"] if l["latest"])
    if b.get("bars"):
        last = b["bars"][-1]
        return [
            Part(FRESHNESS, f"{title}: newest point dated {b['newest_date']}", CLEAN, None),
            Part(DEFECTS, f"{title}: points of the series", CLEAN, None),
            Part(AVERAGE, f"{title}: the bars, {b['bars'][0]['label']} to {last['label']} (latest {last['display']} bps)",
                 NOT_AUTO_VERIFIED, BARS_RULE),
            Part(SOURCE, f"{title}: where the plotted history comes from", NOT_AUTO_VERIFIED,
                 f"{src['line']} Each point is {src['what']}, read by the tool and kept in the history store; the file each point came from is in the series file. "
                 f"Read: {b['window']['first']} to {b['window']['last']}. Latest: {ends}. No second source checks the history, "
                 "and the chart's figures are not compared with the draft."),
        ]
    if b.get("groups"):
        shown = "; ".join(f"{g['label']}: " + ", ".join(f"{x['subject']} {x['display']}" for x in g["bars"]) for g in b["groups"])
        return [
            Part(FRESHNESS, f"{title}: newest point dated {b['newest_date']}", CLEAN, None),
            Part(DEFECTS, f"{title}: points of the series", CLEAN, None),
            Part(AVERAGE, f"{title}: the bars, {b['groups'][0]['label']} to {b['groups'][-1]['label']}", NOT_AUTO_VERIFIED,
                 f"{GROUPS_RULE} Plotted: {shown}."),
            Part(SOURCE, f"{title}: where the plotted history comes from", NOT_AUTO_VERIFIED,
                 f"{src['line']} Each point is {src['what']}, read by the tool and kept in the history store; the file each point came from is in the series file. "
                 f"Read: {b['window']['first']} to {b['window']['last']}. Latest: {ends}. No second source checks the history, "
                 "and the chart's figures are not compared with the draft."),
        ]
    return [
        Part(FRESHNESS, f"{title}: newest point dated {b['newest_date']}", CLEAN, None),
        Part(DEFECTS, f"{title}: points of the series", CLEAN, None),
        Part(SOURCE, f"{title}: where the plotted history comes from", NOT_AUTO_VERIFIED,
             f"{src['line']} Each point is {src['what']}, read by the tool and kept in the history store; the file each point came from is in the series file. Plotted: "
             f"{b['window']['points']} points a line, {b['window']['first']} to {b['window']['last']}. Latest: {ends}. "
             "No second source checks the history, and the chart's figures are not compared with the draft."),
    ]


def store_chart_blocks(db_path: Optional[Union[Path, str]], week_ending: date, on_event: Optional[Observer] = None,
                       specs: Iterable[StoreSpec] = DRAWN, closed: bool = False) -> tuple[list[dict[str, Any]], dict[str, dict[str, bytes]]]:
    """Each store chart's block, and the files of the drawn ones ({chart_id: {"png", "json"}})."""
    blocks: list[dict[str, Any]] = []
    files: dict[str, dict[str, bytes]] = {}
    for spec in specs:
        emit(on_event, PIECE_STARTED, spec.title)
        series = with_bars(fetch_source(on_event, f"{source_of(spec)['name']}, {spec.key}", read_store_series, db_path, spec, week_ending, closed))
        png = _drawer(spec).render_png(series) if series.drawn else None
        series_json = series_file(series) if png else None
        blocks.append(store_chart_block(series, png, series_json))
        if png:
            files[spec.id] = {"png": png, "json": series_json}
            emit(on_event, PIECE_FINISHED, spec.title, detail="drawn")
        else:
            stop = next(d.message for d in series.defects if d.blocking)
            emit(on_event, PART_SKIPPED, spec.title, detail=f"Not drawn: {stop}")
    return blocks, files
