"""Drawing a several-line chart (the T-bill yields) from a series read out of the history store, as a PNG.

The counterpart of ``charts/draw.py`` for ``charts/store_series.py``: the same matplotlib rules (``Figure`` and the Agg canvas
directly, never pyplot, no global setting, the font named on every text), the same theme and title, the same 6.0 x 3.0 in at
200 dpi.  One line per tenor in the theme's colours, one point a month (the mean of the month's auctions, as #49.2026 plots it:
its 75 points are each tenor's monthly mean to within 0.05), an end label for each line, a legend below.  A float is only used to place a
point; every number printed on the picture is the point's own Decimal at the spec's ``label_decimals``.  No average line: the
published T-bill chart has none.
"""

from __future__ import annotations

import io
import math
from datetime import date
from decimal import Decimal

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.lines import Line2D

from cytonn_weekly.charts import draw
from cytonn_weekly.charts.store_series import StoreSeries, window_start
from cytonn_weekly.common import report_theme as theme
from cytonn_weekly.common.formatting import PCT, fmt_value

LABEL_GAP_PX = 26    # end labels closer than this (9 pt text at 200 dpi is about 25 px tall) are pushed apart
Y_STEP = 5           # #49.2026: 5.0% to 20.0% in steps of 5 over monthly means of 7.5% to 13.0%


def y_axis(low: float, high: float) -> tuple[int, int, list[int]]:
    """(bottom, top, ticks): from the multiple of ``Y_STEP`` below ``low`` to one step above the first at or above ``high``."""
    bottom = math.floor(low / Y_STEP) * Y_STEP
    top = (math.ceil(high / Y_STEP) + 1) * Y_STEP
    return bottom, top, list(range(bottom, top + 1, Y_STEP))


def monthly(points) -> list[tuple[date, Decimal]]:
    """(first of the month, the mean of its points), oldest first: the published chart's one point a month."""
    months: dict[date, list[Decimal]] = {}
    for p in points:
        months.setdefault(p.day.replace(day=1), []).append(p.value)
    return [(m, sum(v) / len(v)) for m, v in sorted(months.items())]


def ticks(series: StoreSeries) -> list[date]:
    """The first of every month from the window-start month to the report month, as #38 and #49.2026 print them."""
    day, last = window_start(series.spec, series.week_ending), series.week_ending.replace(day=1)
    out = []
    while day <= last:
        out.append(day)
        day = day.replace(year=day.year + day.month // 12, month=day.month % 12 + 1)
    return out


def spread(positions: list[float], gap: float) -> list[float]:
    """Move end-label positions (pixels, any order) apart so no two are closer than ``gap``, keeping their order and moving
    them as little as possible (least squares: shifted by ``i * gap`` and pooled where they would cross).  Returns the new
    positions in the input order."""
    order = sorted(range(len(positions)), key=lambda i: positions[i])
    blocks: list[list[float]] = []    # pooled runs of [mean, count] over q_i = position_i - i * gap, which must not decrease
    for slot, i in enumerate(order):
        blocks.append([positions[i] - slot * gap, 1.0])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            (m2, n2), (m1, n1) = blocks.pop(), blocks.pop()
            blocks.append([(m1 * n1 + m2 * n2) / (n1 + n2), n1 + n2])
    out = [0.0] * len(positions)
    slot = 0
    for mean, count in blocks:
        for _ in range(int(count)):
            out[order[slot]] = mean + slot * gap
            slot += 1
    return out


def shown(series: StoreSeries):
    """Each line's monthly means inside the window (the store reader already read only those points)."""
    return [(line.subject, monthly(line.points)) for line in series.lines]


def alt_text(series: StoreSeries) -> str:
    """What the picture shows, in words: the caption, the window and the figures printed on it."""
    spec, lines = series.spec, shown(series)
    first = min(p[0][0] for _, p in lines if p)
    last = max(p[-1][0] for _, p in lines if p)
    ends = "; ".join(f"{name} {fmt_value(p[-1][1], PCT, spec.label_decimals)}" for name, p in lines if p)
    return (f"{spec.caption}. Line chart of each month's average yield for the {', '.join(n for n, _ in lines)} papers from "
            f"{first:%B %Y} to {last:%B %Y} (the month so far); the latest are {ends}.")


def render_png(series: StoreSeries) -> bytes:
    out = io.BytesIO()
    figure(series).savefig(out, format="png", dpi=draw.DPI, metadata={"Software": None})
    return out.getvalue()


def figure(series: StoreSeries) -> Figure:
    """The chart as a matplotlib Figure on an Agg canvas.  Raises ValueError for a series with a blocking defect."""
    if not series.drawn:
        raise ValueError(f"{series.spec.id} is not drawn; it has blocking defects")
    lines = [(name, pts) for name, pts in shown(series) if pts]
    values = [float(v) for _, pts in lines for _, v in pts]
    bottom, top, y_marks = y_axis(min(values), max(values))
    font = draw.chart_font()
    text = {"fontfamily": font, "fontsize": theme.CHART_TEXT_PT, "fontweight": "bold", "color": theme.CHART_TEXT}

    fig = Figure(figsize=(draw.WIDTH_IN, draw.HEIGHT_IN), dpi=draw.DPI)
    canvas = FigureCanvasAgg(fig)
    fig.subplots_adjust(left=0.09, right=0.91, top=0.88, bottom=0.3)    # the legend sits under the month labels
    draw.title_block(fig, canvas, f"{theme.CHART_TITLE_PREFIX}{series.spec.name}", font)

    ax = fig.add_subplot()
    ax.set_ylim(bottom, top)
    marks = ticks(series)
    ax.set_xlim(marks[0], max(pts[-1][0] for _, pts in lines))
    ax.grid(False)
    handles = []
    for name, pts in lines:
        colour = theme.TBILL_LINES[name]
        ax.plot([d for d, _ in pts], [float(v) for _, v in pts], color=colour, linewidth=theme.CHART_LINE_PT)
        handles.append(Line2D([], [], color=colour, linewidth=theme.CHART_LINE_PT, label=name))

    # End labels: each at its line's last point, pushed apart where the lines finish close together.
    ends = [(name, pts[-1]) for name, pts in lines]
    px = [float(ax.transData.transform((draw.date2num(d), float(v)))[1]) for _, (d, v) in ends]
    placed = spread(px, LABEL_GAP_PX)
    for (name, (d, v)), was, now in zip(ends, px, placed):
        ax.annotate(fmt_value(v, PCT, series.spec.label_decimals), (d, float(v)),
                    xytext=(4, (now - was) * 72 / draw.DPI), textcoords="offset points", ha="left", va="center",
                    annotation_clip=False, gid=f"end-label-{name}", **text)

    ax.set_xticks(marks, labels=[f"{d:%b-%y}" for d in marks], rotation=90, **text)
    ax.set_yticks(y_marks, labels=[f"{v:.1f}%" for v in y_marks], **text)
    ax.tick_params(color=theme.CHART_AXIS_LINE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(theme.CHART_AXIS_LINE)
    fig.legend(handles=handles, loc=theme.LEGEND_LOC, ncol=len(handles), frameon=False,
               prop={"family": font, "size": theme.CHART_TEXT_PT, "weight": "bold"})
    return fig
