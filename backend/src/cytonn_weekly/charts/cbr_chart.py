from __future__ import annotations

import io
import json
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, localcontext
from typing import Any, Optional

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.lines import Line2D

from cytonn_weekly.charts import draw
from cytonn_weekly.charts.block import AVERAGE, DEFECTS, FRESHNESS, POINT, SERIES_DEFECT_FLAG, SOURCE, Part, _flag
from cytonn_weekly.charts.series import read_series
from cytonn_weekly.charts.specs import ChartSpec
from cytonn_weekly.charts.store import CBR_ID, sha256
from cytonn_weekly.common import report_theme as theme
from cytonn_weekly.common.formatting import PCT, fmt_value, round_half_up
from cytonn_weekly.review.figures import parse_number
from cytonn_weekly.review.model import CLEAN, NOT_AUTO_VERIFIED
from cytonn_weekly.weekly.workbook import Workbook

TITLE = "Central Bank Rate chart"
# The issues print this chart with no lead-in (#32, #40 and #49.2026), so the caption is only the picture's alt text and the placeholder's words.
CAPTION = "Central Bank Rate (CBR)"
PROVENANCE = "from the analyst workbook and CBK's press release, not verified"
WINDOW_YEARS = 5
MAX_AGE_DAYS = 100     # with no earlier release to go by: the Committee meets about every two months
SPEC = ChartSpec(
    id=CBR_ID, title=TITLE, caption=CAPTION, sheet="CBR Rates", header="Date", unit="pct", window_years=WINDOW_YEARS,
    # Freshness is judged against the meetings, below. The sheet dates a meeting loosely (11 August 2026 is on its 31 August row).
    newest_not_before_days=-366 * WINDOW_YEARS, ceiling_days=31, quoted=(), decimals=2, name="Central Bank Rate (CBR)", min_points=20,
)


@dataclass(frozen=True)
class RatePoint:
    day: date
    value: Decimal      # percentage points
    source: str


def _pct(value: Decimal, decimals: int = 2) -> str:
    return fmt_value(value, PCT, decimals)


def average(points: list[RatePoint]) -> Decimal:
    """The mean of the points shown, as the sheet's own 5-Year Average column takes it: over its rows, however they are spaced."""
    with localcontext() as ctx:
        ctx.prec = 50
        return sum((p.value for p in points), Decimal(0)) / len(points)


def points_from(book: Optional[Workbook], workbook: str, release: dict[str, Any], previous: Optional[dict[str, Any]],
                week_ending: date) -> tuple[list[RatePoint], tuple[Any, ...], Optional[str]]:
    """(points, defects of the rows shown, why not drawn).

    The rows of the sheet from the first of the meeting's month five years back, ending on this week's decision: the sheet's own
    row for the month when it has one, else CBK's press release. The sheet has to agree with the releases on this decision and on
    the rate before it, and has to reach the previous meeting; anything else stops the chart, and nothing is repaired."""
    if book is None:
        return [], (), "its history is in the fixed income workbook's 'CBR Rates' sheet, and no workbook was sent for this week"
    series = read_series(book, SPEC, week_ending)
    stop = next((d.message for d in series.defects if d.blocking), None)
    if stop:
        return [], (), stop
    meeting: date = release["meeting"]
    month, start = meeting.replace(day=1), date(meeting.year - WINDOW_YEARS, meeting.month, 1)
    shown = [p for p in series.points if p.day >= start]
    earlier, now = [p for p in shown if p.day < month], [p for p in shown if p.day >= month]
    since = previous["meeting"].replace(day=1) if previous else meeting - timedelta(days=MAX_AGE_DAYS)
    if not earlier or earlier[-1].day < since:
        newest = f"{earlier[-1].day.isoformat()}" if earlier else "none"
        return [], (), f"the '{SPEC.sheet}' sheet has no row for the meeting before this one (its newest earlier row: {newest})"

    rate = parse_number(release["rate"])
    was = release["previous_rate"] if release["previous_rate"] is not None else previous["rate"] if previous else None
    if was is None and release["decision"] == "hold":
        was = release["rate"]
    for p, cbk in [(p, rate) for p in now] + ([(earlier[-1], parse_number(was))] if was is not None else []):
        if p.value != cbk:
            return [], (), (f"the '{SPEC.sheet}' sheet has {_pct(p.value)} at {p.cell} ({p.day.isoformat()}) where CBK's press "
                            f"release has {_pct(cbk)}; correct the sheet and draft again")

    points = [RatePoint(p.day, p.value, f"{workbook}, '{SPEC.sheet}'!{p.cell}") for p in shown]
    if not now:
        points.append(RatePoint(meeting, rate, release["url"]))
    first_row = min(p.row for p in shown)
    left_out = tuple(d for d in series.defects if d.cells and any(int(c.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ")) >= first_row for c in d.cells))
    return points, left_out, None


def label_place(ys: list[float], days: list[date], level: float) -> tuple[int, bool]:
    """(the point the average's label starts at, whether it sits above its line): the longest stretch the rate spends on one side of
    the average, with the label on the other side, so the two never meet."""
    best, start = (timedelta(-1), 0), 0
    for i in range(1, len(ys) + 1):
        if i == len(ys) or (ys[i] > level) != (ys[start] > level):
            best = max(best, (days[i - 1] - days[start], start))
            start = i
    return best[1], ys[best[1]] <= level


def figure(points: list[RatePoint]) -> Figure:
    font = draw.chart_font()
    text = {"fontfamily": font, "fontsize": theme.CHART_TEXT_PT, "fontweight": "bold", "color": theme.CHART_TEXT}
    xs, ys, mean = [p.day for p in points], [float(p.value) for p in points], average(points)
    top = (int(max(ys) // 2) + 1) * 2
    fig = Figure(figsize=(draw.WIDTH_IN, draw.HEIGHT_IN), dpi=draw.DPI)
    canvas = FigureCanvasAgg(fig)
    fig.subplots_adjust(left=0.1, right=0.91, top=0.88, bottom=0.3)
    draw.title_block(fig, canvas, f"{theme.CHART_TITLE_PREFIX}{SPEC.name}", font)
    ax = fig.add_subplot()
    ax.set_ylim(0, top)
    ax.set_xlim(xs[0], xs[-1])
    ax.plot(xs, ys, color=theme.CHART_LINE, linewidth=theme.CHART_LINE_PT)
    dashes = {"color": theme.AVERAGE_LINE, "linewidth": theme.AVERAGE_LINE_PT, "linestyle": (0, (5, 3))}
    ax.axhline(float(mean), **dashes)
    at, above = label_place(ys, xs, float(mean))
    ax.annotate(f" 5-Year Average = {_pct(mean, 1)}", (xs[at], float(mean)), textcoords="offset points", ha="left", gid="average-label",
                xytext=(0, draw.LABEL_GAP_PT if above else -draw.LABEL_GAP_PT), va="bottom" if above else "top", **text)
    peak = ys.index(max(ys))
    ax.annotate(_pct(points[0].value), (xs[0], ys[0]), xytext=(4, 5), textcoords="offset points", ha="left", va="bottom", **text)
    ax.annotate(_pct(points[peak].value), (xs[peak], ys[peak]), xytext=(0, -5), textcoords="offset points", ha="left", va="top", **text)
    ax.annotate(_pct(points[-1].value), (xs[-1], ys[-1]), xytext=(4, 0), textcoords="offset points", ha="left", va="center",
                annotation_clip=False, gid="end-label", **text)
    marks, day = [], xs[0].replace(day=1)
    while day <= xs[-1]:     # every second month, as the published chart
        if day >= xs[0]:
            marks.append(day)
        day = date(day.year + (day.month + 1) // 12, (day.month + 1) % 12 + 1, 1)
    ax.set_xticks(marks, labels=[f"{d:%b-%y}" for d in marks], rotation=90, **text)
    ax.set_yticks(range(0, top + 1, 2), labels=[f"{v:.2f}%" for v in range(0, top + 1, 2)], **text)
    ax.tick_params(color=theme.CHART_AXIS_LINE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(theme.CHART_AXIS_LINE)
    fig.legend(handles=[Line2D([], [], color=theme.CHART_LINE, linewidth=theme.CHART_LINE_PT, label="CBR Rate"),
                        Line2D([], [], label="5-Year Average", **dashes)],
               loc=theme.LEGEND_LOC, ncol=2, frameon=False, prop={"family": font, "size": theme.CHART_TEXT_PT, "weight": "bold"})
    return fig


def render_png(points: list[RatePoint]) -> bytes:
    out = io.BytesIO()
    figure(points).savefig(out, format="png", dpi=draw.DPI, metadata={"Software": None})
    return out.getvalue()


def series_file(points: list[RatePoint], defects: tuple[Any, ...], week_ending: date) -> bytes:
    return json.dumps({
        "chart_id": CBR_ID, "week_ending": week_ending.isoformat(), "origin": "store", "key": "cbr", "unit": "pct",
        "lines": [{"subject": "Central Bank Rate", "points": [[p.day.isoformat(), str(p.value), p.source, _pct(p.value)] for p in points]}],
        "defects": [{"kind": d.kind, "message": d.message, "cells": list(d.cells), "blocking": False} for d in defects],
        "bars": [], "groups": [],
    }, sort_keys=True, separators=(",", ":")).encode("utf-8")


def build(book: Optional[Workbook], workbook: str, release: dict[str, Any], previous: Optional[dict[str, Any]],
          week_ending: date) -> tuple[Optional[dict[str, Any]], dict[str, bytes], Optional[str]]:
    """(block, files, why): the drawn chart, or ``(None, {}, why)`` when it cannot be drawn and the Word file keeps the placeholder."""
    points, defects, why = points_from(book, workbook, release, previous, week_ending)
    if why:
        return None, {}, why
    png, series_json, bid = render_png(points), series_file(points, defects, week_ending), f"chart_{CBR_ID}"
    first, last, mean = points[0], points[-1], average(points)
    return {
        "kind": "chart", "id": bid, "chart_id": CBR_ID, "title": TITLE, "caption": CAPTION, "print_caption": False,
        "status": "drawn", "unit": "pct", "origin": "store", "reason": None, "unblock": None,
        "source": {"origin": "store", "key": "cbr", "name": f"{workbook}, '{SPEC.sheet}'", "provenance": PROVENANCE,
                   "line": f"{PROVENANCE[0].upper()}{PROVENANCE[1:]}.", "export_line": "Source: CBK", "what": "the rate on one row of the sheet"},
        "points": len(points), "newest_date": last.day.isoformat(),
        "window": {"years": WINDOW_YEARS, "first": first.day.isoformat(), "last": last.day.isoformat(), "points": len(points)},
        "lines": [{"subject": "Central Bank Rate", "points": len(points), "first": first.day.isoformat(), "last": last.day.isoformat(),
                   "latest": {"display": _pct(last.value), "value": str(last.value), "source": last.source}}],
        "bars": [], "groups": [], "last_value": None, "stated": None, "average": None,
        "average_line": {"display": _pct(mean, 1), "value": str(round_half_up(mean, 4))},
        "png_sha256": sha256(png), "series_sha256": sha256(series_json),
        "alt": (f"Line chart of the Central Bank Rate from {first.day:%B %Y} ({_pct(first.value)}) to {last.day:%B %Y} "
                f"({_pct(last.value)}), with a dashed line at its five-year average of {_pct(mean, 1)}."),
        "defects": [{"kind": d.kind, "message": d.message, "cells": list(d.cells), "blocking": False} for d in defects],
        "checks": {POINT: [], AVERAGE: [], FRESHNESS: [],
                   DEFECTS: [_flag(SERIES_DEFECT_FLAG, f"{bid}#{DEFECTS}", d.message) for d in defects]},
    }, {"png": png, "json": series_json}, None


def parts(b: dict[str, Any]) -> list[Part]:
    title, line, window = b["title"], b["lines"][0], b["window"]
    return [
        Part(FRESHNESS, f"{title}: last point {line['latest']['display']} on {b['newest_date']}, as in CBK's press release", CLEAN, None),
        Part(DEFECTS, f"{title}: rows of the series", CLEAN, None),
        Part(AVERAGE, f"{title}: 5-year average, {b['average_line']['display']}", NOT_AUTO_VERIFIED,
             f"Worked out by the tool as the mean of the {window['points']} points shown, {window['first']} to {window['last']}, the way the "
             "sheet's own 5-Year Average column does it. The sheet has more rows for some years than others, so those years weigh more."),
        Part(SOURCE, f"{title}: where the plotted history comes from", NOT_AUTO_VERIFIED,
             f"{b['source']['line']} This decision and the rate before it agree with CBK's press releases; no second source checks the "
             "earlier rows."),
    ]
