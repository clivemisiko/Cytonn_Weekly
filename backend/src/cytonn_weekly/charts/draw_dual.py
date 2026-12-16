"""Drawing the import cover chart (months of import cover and forex reserves on two axes) from a series read out of the history store.

The same matplotlib rules as the other drawers (``Figure`` and the Agg canvas directly, never pyplot, no global setting, the font named
on every text), the same theme and title, the same 6.0 x 3.0 in at 200 dpi.  As the published chart (issues #38 and #49, looked at): months of
cover on the left axis in steps of 0.5, reserves in USD billion on the right, a red dashed line at the statutory 4.0 months labelled "4.0",
a tick every month, an end label on each line (months to one decimal, reserves in billions to one), the legend stacked below.  The end labels sit inside the picture, the higher line's above it and the lower's below.  The axis rules are
inferred from that one chart.  A float only places a point; the labels are worked out from the points' own Decimals and rounded half up.
"""

from __future__ import annotations

import io
import math
from decimal import Decimal

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.lines import Line2D

from cytonn_weekly.charts import draw
from cytonn_weekly.charts.draw_lines import ticks
from cytonn_weekly.charts.store_series import StoreSeries
from cytonn_weekly.common import report_theme as theme
from cytonn_weekly.common.formatting import round_half_up

STATUTORY_MONTHS = 4.0
# The legend, axis titles and colours as #38 and #49.2026 print them (checked 2026-12-15).
STATUTORY_LABEL = "Statutory Requirement (4.0-months of import cover)"
LEGEND = ("Months of Import Cover (MIC)", STATUTORY_LABEL, "Forex Reserves (USD bns)")
AXIS_TITLES = ("Import Cover(Months)", "Forex Reserves (bn)")
RESERVES_STEP = 2          # USD billion
MONTHS_STEP = 0.5
HEIGHT_IN = 3.6            # the published legend is stacked under the month labels
COLOURS = (theme.BLUE, theme.GREEN)


def months_axis(low: float, high: float) -> tuple[int, int, list[int]]:
    """(bottom, top, ticks) for months of cover, a tick every month: from two below the lower of the lowest point and the statutory
    line, to the whole number at or above the highest point (one more when it is within 0.15 of it).  Published: 2.0 to 7.0."""
    bottom = math.floor(min(low, STATUTORY_MONTHS)) - 2
    top = math.ceil(high) + (1 if math.ceil(high) - high < 0.15 else 0)
    return bottom, top, [bottom + MONTHS_STEP * n for n in range(int((top - bottom) / MONTHS_STEP) + 1)]


def reserves_axis(high: float) -> tuple[int, list[int]]:
    """(top, ticks) for reserves in USD billion, from zero in steps of 2, one step above the highest point's (published: 0 to 18 over 15.3)."""
    top = (math.ceil(high / RESERVES_STEP) + 1) * RESERVES_STEP
    return top, list(range(0, top + 1, RESERVES_STEP))


def billions(mn: Decimal) -> Decimal:
    return mn / 1000


def label(value: Decimal, decimals: int = 1) -> str:
    return f"{round_half_up(value, decimals):.{decimals}f}"


def _lines(series: StoreSeries):
    if not series.drawn or len(series.lines) != 2 or not all(line.points for line in series.lines):
        raise ValueError(f"{series.spec.id} is not drawn; it has blocking defects")
    return series.lines[0], series.lines[1]


def alt_text(series: StoreSeries) -> str:
    months, reserves = _lines(series)
    first = min(months.points[0].day, reserves.points[0].day)
    last = max(months.points[-1].day, reserves.points[-1].day)
    return (f"{series.spec.caption}. Line chart of weekly points for months of import cover and forex reserves in USD billion, from "
            f"{draw._day(first)} to {draw._day(last)}, with the statutory requirement of {STATUTORY_MONTHS:.1f} months marked; the latest are "
            f"{label(months.points[-1].value)} months and USD {label(billions(reserves.points[-1].value))} billion.")


def render_png(series: StoreSeries) -> bytes:
    out = io.BytesIO()
    figure(series).savefig(out, format="png", dpi=draw.DPI, metadata={"Software": None})
    return out.getvalue()


def figure(series: StoreSeries) -> Figure:
    """The chart as a matplotlib Figure on an Agg canvas.  Raises ValueError for a series with a blocking defect."""
    months, reserves = _lines(series)
    month_values = [float(p.value) for p in months.points]
    bn_values = [float(billions(p.value)) for p in reserves.points]
    bottom, top, month_marks = months_axis(min(month_values), max(month_values))
    bn_top, bn_marks = reserves_axis(max(bn_values))
    font = draw.chart_font()
    text = {"fontfamily": font, "fontsize": theme.CHART_TEXT_PT, "fontweight": "bold", "color": theme.CHART_TEXT}

    fig = Figure(figsize=(draw.WIDTH_IN, HEIGHT_IN), dpi=draw.DPI)
    canvas = FigureCanvasAgg(fig)
    fig.subplots_adjust(left=0.1, right=0.88, top=0.9, bottom=0.38)
    draw.title_block(fig, canvas, f"{theme.CHART_TITLE_PREFIX}{series.spec.name}", font)

    ax = fig.add_subplot()
    ax2 = ax.twinx()
    ax.set_ylim(bottom, top)
    ax2.set_ylim(0, bn_top)
    ax.grid(False)
    marks = ticks(series)
    first = min(months.points[0].day, reserves.points[0].day)
    ax.set_xlim(marks[0] if first < marks[0] else first, max(months.points[-1].day, reserves.points[-1].day))

    requirement = ax.axhline(STATUTORY_MONTHS, color=theme.RED, linewidth=theme.AVERAGE_LINE_PT, linestyle="--", gid="statutory-line")
    left, right = ax.get_xlim()
    ax.annotate(f"{STATUTORY_MONTHS:.1f}", (left + (right - left) * 0.2, STATUTORY_MONTHS), xytext=(4, 3), textcoords="offset points",
                ha="left", va="bottom", gid="statutory-label", **text)
    ax.plot([p.day for p in months.points], month_values, color=COLOURS[0], linewidth=theme.CHART_LINE_PT)
    ax2.plot([p.day for p in reserves.points], bn_values, color=COLOURS[1], linewidth=theme.CHART_LINE_PT)

    # End labels: inside the picture, left of each line's last point (the right axis' own numbers sit outside it).  The higher line's label
    # goes above its line and the lower line's below, so the two never meet, however close the lines finish (they share the picture, not an axis).
    ends = [("months", ax, months.points[-1], month_values[-1], label(months.points[-1].value)),
            ("reserves", ax2, reserves.points[-1], bn_values[-1], label(billions(reserves.points[-1].value)))]
    px = [float(a.transData.transform((draw.date2num(p.day), v))[1]) for _, a, p, v, _ in ends]
    upper = px.index(max(px))
    for i, (name, a, p, v, shown) in enumerate(ends):
        above = i == upper
        a.annotate(shown, (p.day, v), xytext=(-3, 6 if above else -6), textcoords="offset points", ha="right",
                   va="bottom" if above else "top", annotation_clip=False, gid=f"end-label-{name}", **text)

    ax.set_xticks(marks, labels=[f"{d:%b-%y}" for d in marks], rotation=90, **text)
    ax.set_yticks(month_marks, labels=[f"{v:.1f}" for v in month_marks], **text)
    ax2.set_yticks(bn_marks, labels=[f"{v:.1f}" for v in bn_marks], **text)
    ax.set_ylabel(AXIS_TITLES[0], **text)
    ax2.set_ylabel(AXIS_TITLES[1], **text)
    for a in (ax, ax2):
        a.tick_params(color=theme.CHART_AXIS_LINE)
        a.spines["top"].set_visible(False)
        a.spines["bottom"].set_color(theme.CHART_AXIS_LINE)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color(theme.CHART_AXIS_LINE)
    ax2.spines["right"].set_color(theme.CHART_AXIS_LINE)
    handles = [Line2D([], [], color=COLOURS[0], linewidth=theme.CHART_LINE_PT, label=LEGEND[0]),
               Line2D([], [], color=theme.RED, linewidth=theme.AVERAGE_LINE_PT, linestyle="--", label=LEGEND[1]),
               Line2D([], [], color=COLOURS[1], linewidth=theme.CHART_LINE_PT, label=LEGEND[2])]
    fig.legend(handles=handles, loc=theme.LEGEND_LOC, ncol=1, frameon=False,
               prop={"family": font, "size": theme.CHART_TEXT_PT - 1, "weight": "bold"})
    return fig
