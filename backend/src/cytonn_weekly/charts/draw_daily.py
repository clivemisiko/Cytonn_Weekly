"""Drawing the interbank rates chart (one line of daily points) from a series read out of the history store, as a PNG.

The same matplotlib rules as the other drawers (``Figure`` and the Agg canvas directly, never pyplot, no global setting, the font named on
every text), the same theme and title, the same 6.0 x 3.0 in at 200 dpi.  As the published chart (Cytonn Weekly #46.2026, looked at): one
dark-green line of daily points, no legend, the rate at the end of the line to one decimal ("8.8%"), the y axis in percent from 0.0% in
steps of 5 (25.0% over a highest point of about 17.4%), a tick every second month under the line ("Nov 22", "Jan 23", ...) written
vertically.  The axis rule is inferred from that one chart.  A float only places a point; the label is worked out from the point's own Decimal.
"""

from __future__ import annotations

import io
import math
from datetime import date

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from cytonn_weekly.charts import draw
from cytonn_weekly.charts.store_series import StoreLine, StoreSeries, window_start
from cytonn_weekly.common import report_theme as theme
from cytonn_weekly.common.formatting import PCT, fmt_value

STEP = 5       # percent


def y_axis(high: float) -> tuple[int, int]:
    """(top, step): from zero in steps of 5, to one tick above the first tick at or over the highest point (published: 25.0% over about 17.4%)."""
    return (math.ceil(high / STEP) + 1) * STEP, STEP


def ticks(series: StoreSeries) -> list[date]:
    """The first of the window-start month, then every second month, up to the report month (published: Nov 22 to Nov 26)."""
    day, last = window_start(series.spec, series.week_ending), series.week_ending.replace(day=1)
    out = []
    while day <= last:
        out.append(day)
        month = day.month + 1
        day = day.replace(year=day.year + month // 12, month=month % 12 + 1)
    return out


def line_of(series: StoreSeries) -> StoreLine:
    if not series.drawn or len(series.lines) != 1 or not series.lines[0].points:
        raise ValueError(f"{series.spec.id} is not drawn; it has blocking defects")
    return series.lines[0]


def alt_text(series: StoreSeries) -> str:
    line = line_of(series)
    return (f"{series.spec.caption}. Line chart of the daily {series.spec.name.lower()} from {draw._day(line.points[0].day)} to "
            f"{draw._day(line.points[-1].day)}; the latest is {fmt_value(line.points[-1].value, PCT, series.spec.label_decimals)}.")


def render_png(series: StoreSeries) -> bytes:
    out = io.BytesIO()
    figure(series).savefig(out, format="png", dpi=draw.DPI, metadata={"Software": None})
    return out.getvalue()


def figure(series: StoreSeries) -> Figure:
    """The chart as a matplotlib Figure on an Agg canvas.  Raises ValueError for a series with a blocking defect."""
    line = line_of(series)
    top, step = y_axis(max(float(p.value) for p in line.points))
    font = draw.chart_font()
    text = {"fontfamily": font, "fontsize": theme.CHART_TEXT_PT, "fontweight": "bold", "color": theme.CHART_TEXT}

    fig = Figure(figsize=(draw.WIDTH_IN, draw.HEIGHT_IN), dpi=draw.DPI)
    canvas = FigureCanvasAgg(fig)
    fig.subplots_adjust(left=0.09, right=0.97, top=0.88, bottom=0.22)
    draw.title_block(fig, canvas, f"{theme.CHART_TITLE_PREFIX}{series.spec.name}", font)

    ax = fig.add_subplot()
    ax.set_ylim(0, top)
    marks = ticks(series)
    ax.set_xlim(min(marks[0], line.points[0].day), line.points[-1].day)
    ax.grid(False)
    ax.plot([p.day for p in line.points], [float(p.value) for p in line.points], color=theme.GREEN, linewidth=theme.CHART_LINE_PT,
            gid="interbank-line")
    last = line.points[-1]
    ax.annotate(fmt_value(last.value, PCT, series.spec.label_decimals), (last.day, float(last.value)), xytext=(0, 6),
                textcoords="offset points", ha="right", va="bottom", annotation_clip=False, gid="end-label", **text)
    ax.set_xticks(marks, labels=[f"{d:%b %y}" for d in marks], rotation=90, **text)
    ax.set_yticks(range(0, top + 1, step), labels=[f"{v:.1f}%" for v in range(0, top + 1, step)], **text)
    ax.tick_params(color=theme.CHART_AXIS_LINE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(theme.CHART_AXIS_LINE)
    return fig
