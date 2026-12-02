"""Drawing the money-market chart (five bars) as a PNG.

The same matplotlib rules as the other drawers (``Figure`` and the Agg canvas directly, never pyplot, no global setting, the font named on
every text), the same theme, title and size.  As the published chart (Cytonn Weekly, issue of 27 November 2026, looked at): the Cytonn fund's
bar yellow and the other four green, each value printed above its bar to one decimal with a percent sign, the y axis in percent from a
raised floor (5.0% to 13.0% in steps of 2 over bars of 8.7% to 11.1%), the labels under the bars on two lines, no grid, no legend.  The
axis rule is inferred from that one chart.  A float only places a bar; every number printed is rounded half up from the Decimal.
"""

from __future__ import annotations

import io
import math
from decimal import Decimal

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from cytonn_weekly.charts import draw
from cytonn_weekly.charts.mmf_block import NAME, MmfBar, shown
from cytonn_weekly.common import report_theme as theme

FLOOR_GAP = 3        # the bottom is the largest odd whole number at least this far below the lowest bar
TOP_GAP = 1.5        # the top is the smallest odd whole number at least this far above the highest bar (room for its label)
STEP = 2


def y_axis(values: list[Decimal]) -> tuple[int, int]:
    """(bottom, top) in percent.  Published: 5 to 13 over bars of 8.7 to 11.1."""
    low, high = float(min(values)), float(max(values))
    bottom = max(2 * math.floor((low - FLOOR_GAP - 1) / 2) + 1, 1)
    top = 2 * math.ceil((high + TOP_GAP - 1) / 2) + 1
    return bottom, top


def render_png(bars: list[MmfBar]) -> bytes:
    out = io.BytesIO()
    figure(bars).savefig(out, format="png", dpi=draw.DPI, metadata={"Software": None})
    return out.getvalue()


def figure(bars: list[MmfBar]) -> Figure:
    """The chart as a matplotlib Figure on an Agg canvas.  Raises ValueError without bars."""
    if not bars:
        raise ValueError("the money market chart has no bars")
    bottom, top = y_axis([b.value for b in bars])
    font = draw.chart_font()
    text = {"fontfamily": font, "fontsize": theme.CHART_TEXT_PT, "fontweight": "bold", "color": theme.CHART_TEXT}

    fig = Figure(figsize=(draw.WIDTH_IN, draw.HEIGHT_IN), dpi=draw.DPI)
    canvas = FigureCanvasAgg(fig)
    fig.subplots_adjust(left=0.11, right=0.98, top=0.88, bottom=0.2)
    draw.title_block(fig, canvas, f"{theme.CHART_TITLE_PREFIX}{NAME}", font)

    ax = fig.add_subplot()
    ax.set_ylim(bottom, top)
    ax.set_xlim(-0.6, len(bars) - 0.4)
    ax.grid(False)
    xs = list(range(len(bars)))
    colours = [theme.BAR_CYTONN if b.key == "cmmf" else theme.BAR for b in bars]
    ax.bar(xs, [float(b.value) - bottom for b in bars], bottom=bottom, width=0.31, color=colours, gid="bars")
    for x, b in zip(xs, bars):
        ax.annotate(shown(b.value), (x, float(b.value)), xytext=(0, 3), textcoords="offset points", ha="center", va="bottom",
                    zorder=5, gid=f"bar-label-{b.key}", **text)
    ax.set_xticks(xs, labels=[b.label for b in bars], **{**text, "fontsize": theme.CHART_TEXT_PT - 1})
    marks = list(range(bottom, top + 1, STEP))
    ax.set_yticks(marks, labels=[f"{m:.1f}%" for m in marks], **text)
    ax.tick_params(axis="x", color=theme.CHART_AXIS_LINE, pad=4)
    ax.tick_params(axis="y", color=theme.CHART_AXIS_LINE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(theme.CHART_AXIS_LINE)
    return fig

