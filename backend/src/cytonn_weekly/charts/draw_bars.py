"""Drawing a monthly-change bar chart (the 91-day T-bill yield growth) from a series read out of the history store, as a PNG.

The same matplotlib rules as ``charts/draw.py`` and ``charts/draw_lines.py`` (``Figure`` and the Agg canvas directly, never pyplot,
no global setting, the font named on every text), the same theme and title, the same 6.0 x 3.0 in at 200 dpi.  As the published
chart (issue id 901, looked at): one bar a month, green for a rise and red for a fall, the change printed on each bar in basis
points to one decimal with a fall in brackets, the months under the axis ("Nov-25", "Sept-26", the last "Nov MTD"), the y axis in
the same style ("80.0", "-", "(10.0)"), no grid, no legend.  A float only places a bar; every number printed is worked out from
the points' own Decimals and rounded half up.
"""

from __future__ import annotations

import io
import math
from decimal import Decimal

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from cytonn_weekly.charts import draw
from cytonn_weekly.charts.store_series import MonthBar, StoreSeries, monthly_changes
from cytonn_weekly.common import report_theme as theme
from cytonn_weekly.common.formatting import round_half_up

STEPS = (1, 2, 5, 10, 20, 25, 50, 100, 200)
MAX_TICKS = 12
HEADROOM = 0.05      # a step is added above when the highest bar's label would sit within this share of the axis of the top


def bps_label(value: Decimal, decimals: int = 1) -> str:
    """A change as the published chart prints it: 73.2, (8.4), and 0.0 for no change."""
    shown = round_half_up(value, decimals)
    return f"({abs(shown):.{decimals}f})" if shown < 0 else f"{abs(shown):.{decimals}f}"


def tick_label(value: int) -> str:
    return "-" if value == 0 else (f"({abs(value):.1f})" if value < 0 else f"{value:.1f}")


def y_axis(low: float, high: float) -> tuple[int, int, int]:
    """(bottom, top, step).  The axis always holds zero.  The step is the smallest of ``STEPS`` that gives at most ``MAX_TICKS``
    intervals; the bottom is one step below the step at or under the lowest bar, room for its label (the published chart runs to
    (30.0) under a lowest bar of (10.6)); the top is the step at or above the highest bar, one more when its label would touch the
    top (80.0 over 73.2).  The published rule is inferred from one chart."""
    lo, hi = min(low, 0.0), max(high, 0.0)
    for step in STEPS:
        bottom = math.floor(lo / step) * step - (step if lo < 0 else 0)
        top = math.ceil(hi / step) * step
        if top - hi < HEADROOM * (top - bottom) and hi > 0:
            top += step
        if (top - bottom) / step <= MAX_TICKS:
            return bottom, top, step
    return bottom, top, step


def bars_of(series: StoreSeries) -> tuple[MonthBar, ...]:
    bars, defects = monthly_changes(series)
    if not series.drawn or defects or not bars:
        raise ValueError(f"{series.spec.id} is not drawn; it has blocking defects")
    return bars


def alt_text(series: StoreSeries) -> str:
    bars = bars_of(series)
    last = bars[-1]
    return (f"{series.spec.caption}. Bar chart of the change in the month's average {series.spec.subjects[0]} yield on the month "
            f"before, in basis points, from {bars[0].label} to {last.label}; the latest is {bps_label(last.bps)} bps.")


def render_png(series: StoreSeries) -> bytes:
    out = io.BytesIO()
    figure(series).savefig(out, format="png", dpi=draw.DPI, metadata={"Software": None})
    return out.getvalue()


def figure(series: StoreSeries) -> Figure:
    """The chart as a matplotlib Figure on an Agg canvas.  Raises ValueError for a series that gives no bars."""
    bars = bars_of(series)
    values = [float(b.bps) for b in bars]
    bottom, top, step = y_axis(min(values), max(values))
    font = draw.chart_font()
    text = {"fontfamily": font, "fontsize": theme.CHART_TEXT_PT, "fontweight": "bold", "color": theme.CHART_TEXT}

    fig = Figure(figsize=(draw.WIDTH_IN, draw.HEIGHT_IN), dpi=draw.DPI)
    canvas = FigureCanvasAgg(fig)
    fig.subplots_adjust(left=0.09, right=0.98, top=0.88, bottom=0.16)
    draw.title_block(fig, canvas, f"{theme.CHART_TITLE_PREFIX}{series.spec.name}", font)

    ax = fig.add_subplot()
    ax.set_ylim(bottom, top)
    ax.set_xlim(-0.6, len(bars) - 0.4)
    ax.grid(False)
    xs = list(range(len(bars)))
    colours = [theme.GREEN if b.bps >= 0 else theme.RED for b in bars]
    ax.bar(xs, values, width=0.55, color=colours, gid="bars")
    for x, b, v in zip(xs, bars, values):
        ax.annotate(bps_label(b.bps), (x, v), xytext=(0, 3 if v >= 0 else -3), textcoords="offset points", ha="center",
                    va="bottom" if v >= 0 else "top", gid=f"bar-label-{b.month.isoformat()}", **text)
    ax.axhline(0, color=theme.CHART_AXIS_LINE, linewidth=0.8)

    ax.set_xticks(xs, labels=[b.label.replace(" ", "\n") for b in bars], **text)
    marks = list(range(bottom, top + 1, step))
    ax.set_yticks(marks, labels=[tick_label(v) for v in marks], **text)
    ax.tick_params(axis="x", length=0, pad=4)
    ax.tick_params(axis="y", color=theme.CHART_AXIS_LINE)
    for side in ("top", "right", "bottom"):
        ax.spines[side].set_visible(False)
    ax.spines["left"].set_color(theme.CHART_AXIS_LINE)
    return fig
