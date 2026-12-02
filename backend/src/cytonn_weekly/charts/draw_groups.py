"""Drawing the T-bill subscription chart (one bar a tenor for each year) from a series read out of the history store, as a PNG.

The same matplotlib rules as the other drawers (``Figure`` and the Agg canvas directly, never pyplot, no global setting, the font named on
every text), the same theme and title, the same 6.0 x 3.0 in at 200 dpi.  As the published chart (Cytonn Weekly #46.2026, looked at): grouped
bars, the 91-day in green, the 182-day in yellow and the 364-day in red, each bar's rate printed above it to one decimal with a percent
sign, the years under the axis ("2023" ... "2026 YTD"), the y axis in percent from 0.0% (750.0% over a highest bar of 540.7%), no grid,
the legend below ("91-day T bill").  The axis rule is inferred from that one chart.  A float only places a bar; every number printed is
worked out from the stored Decimals and rounded half up.
"""

from __future__ import annotations

import io
import math

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Patch

from cytonn_weekly.charts import draw
from cytonn_weekly.charts.store_series import StoreSeries, YearBar, yearly_averages
from cytonn_weekly.common import report_theme as theme
from cytonn_weekly.common.formatting import round_half_up

STEPS = (10, 20, 25, 50, 100, 250, 500, 1000)
MAX_INTERVALS = 4
HEADROOM = 1.1        # the top is the step at or above the highest bar plus a tenth, room for its label


def y_axis(high: float) -> tuple[int, int]:
    """(top, step): the smallest step of ``STEPS`` that gives at most ``MAX_INTERVALS`` intervals from zero to the top.
    Published: 0.0% to 750.0% in steps of 250 over a highest bar of 540.7%."""
    for step in STEPS:
        top = math.ceil(high * HEADROOM / step) * step
        if top / step <= MAX_INTERVALS:
            return top, step
    return top, step


def label(value, decimals: int = 1) -> str:
    return f"{round_half_up(value, decimals):,.{decimals}f}%"


def tenor_name(subject: str) -> str:
    return f"{subject} T bill"


def groups_of(series: StoreSeries) -> tuple[YearBar, ...]:
    groups, defects = yearly_averages(series)
    if not series.drawn or any(d.blocking for d in defects) or not groups:
        raise ValueError(f"{series.spec.id} is not drawn; it has blocking defects")
    return groups


def alt_text(series: StoreSeries) -> str:
    groups = groups_of(series)
    last = groups[-1]
    return (f"{series.spec.caption}. Grouped bar chart of the average subscription rate of the "
            f"{', '.join(s for s, _, _ in last.averages)} T-bills for each of {groups[0].label} to {last.label}; in {last.label} "
            + ", ".join(f"{s} {label(v)}" for s, v, _ in last.averages) + ".")


def render_png(series: StoreSeries) -> bytes:
    out = io.BytesIO()
    figure(series).savefig(out, format="png", dpi=draw.DPI, metadata={"Software": None})
    return out.getvalue()


def figure(series: StoreSeries) -> Figure:
    """The chart as a matplotlib Figure on an Agg canvas.  Raises ValueError for a series that gives no groups."""
    groups = groups_of(series)
    tenors = [s for s, _, _ in groups[0].averages]
    top, step = y_axis(max(float(v) for g in groups for _, v, _ in g.averages))
    colours = [theme.TBILL_LINES.get(t, theme.GREEN) for t in tenors]
    font = draw.chart_font()
    text = {"fontfamily": font, "fontsize": theme.CHART_TEXT_PT, "fontweight": "bold", "color": theme.CHART_TEXT}

    fig = Figure(figsize=(draw.WIDTH_IN, draw.HEIGHT_IN), dpi=draw.DPI)
    canvas = FigureCanvasAgg(fig)
    fig.subplots_adjust(left=0.13, right=0.98, top=0.88, bottom=0.2)
    draw.title_block(fig, canvas, f"{theme.CHART_TITLE_PREFIX}{series.spec.name}", font)

    ax = fig.add_subplot()
    ax.set_ylim(0, top)
    ax.set_xlim(-0.6, len(groups) - 0.4)
    ax.grid(False)
    width = 0.26      # three bars of a group take 0.84 of the way to the next group; a printed rate ('109.7%') is about as wide as one bar
    for k, (tenor, colour) in enumerate(zip(tenors, colours)):
        xs, ys = [], []
        for i, g in enumerate(groups):
            value = next(v for s, v, _ in g.averages if s == tenor)
            xs.append(i + (k - (len(tenors) - 1) / 2) * (width + 0.02))
            ys.append(float(value))
        ax.bar(xs, ys, width=width, color=colour, gid=f"bars-{tenor}")
        # The rates are drawn after the bars and above them (an explicit zorder: matplotlib 3.11 left them under the bars when they were
        # added first).
        for i, (g, x, y) in enumerate(zip(groups, xs, ys)):
            value = next(v for s, v, _ in g.averages if s == tenor)
            ax.annotate(label(value), (x, y), xytext=(0, 3), textcoords="offset points", ha="center", va="bottom", zorder=5,
                        gid=f"bar-label-{g.year}-{tenor}", **{**text, "fontsize": theme.CHART_TEXT_PT - 2})
    ax.axhline(0, color=theme.CHART_AXIS_LINE, linewidth=0.8)
    ax.set_xticks(range(len(groups)), labels=[g.label for g in groups], **text)
    marks = list(range(0, top + 1, step))
    ax.set_yticks(marks, labels=[f"{m:,.1f}%" for m in marks], **text)
    ax.tick_params(axis="x", length=0, pad=4)
    ax.tick_params(axis="y", color=theme.CHART_AXIS_LINE)
    for side in ("top", "right", "bottom"):
        ax.spines[side].set_visible(False)
    ax.spines["left"].set_color(theme.CHART_AXIS_LINE)
    fig.legend(handles=[Patch(facecolor=c, label=tenor_name(t)) for t, c in zip(tenors, colours)], loc=theme.LEGEND_LOC,
               ncol=len(tenors), frameon=False, prop={"family": font, "size": theme.CHART_TEXT_PT - 1, "weight": "bold"})
    return fig
