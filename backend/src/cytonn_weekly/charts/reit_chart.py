"""The Kenya USP REITs bar chart (Real Estate): each REIT's gain from the Kshs 20.0 inception price beside its year-to-date change.

The weekly issue prints it under the REITs paragraph ("Cytonn Report: Kenya USP REITs: Inception vs. 2026 YTD Performance (%)",
issue 47.2026): a pair of bars for each REIT, the inception gain in green and the year-to-date change in yellow, each labelled, a
loss in brackets, with "Source: Nairobi Securities Exchange (NSE) USP Market Statistics" under it.  The figures are the ones the
section already works out from NSE's Ibuka weekly summaries (``real_estate/fetcher.py``): the gain from the unrounded price, and the
change since the last summary of the year before.  Nothing here reads a workbook or asks a model.  Drawing follows the other charts
(``charts/draw.py``): matplotlib's ``Figure`` and Agg canvas directly, no pyplot, no global setting, the font named on every text.

``reit_chart_block`` makes the block (metadata only, as every chart's) and the files of a drawn chart.  A REIT with no price or no
year-start price stops the chart (listed by name); nothing is estimated.
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Optional

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Patch

from cytonn_weekly.charts.block import DEFECTS, FRESHNESS, SERIES_DEFECT_FLAG, SOURCE, STALE_FLAG, Part, _flag
from cytonn_weekly.charts.draw import chart_font, title_block
from cytonn_weekly.charts.store import REIT_CHART_ID, sha256
from cytonn_weekly.common import report_theme as theme
from cytonn_weekly.common.formatting import PCT, fmt_value, is_number, round_half_up
from cytonn_weekly.review.model import CLEAN, NOT_AUTO_VERIFIED

CHART_ID = REIT_CHART_ID
ORIGIN = "reits"
TITLE = "REITs inception and YTD chart"
CAPTION = "The chart below shows the Kenya USP REITs inception and YTD performance in %"
SOURCE_LINE = "Source: Nairobi Securities Exchange (NSE) USP Market Statistics"
PROVENANCE = "worked out by the tool from NSE's USP (Ibuka) weekly summaries"
WIDTH_IN, HEIGHT_IN, DPI = 8.8, 2.7, 200      # 1760 x 540 pixels, the size the issue's picture has
STALE_AFTER_DAYS = 3                          # a summary older than the Friday by more than this is flagged
Y_STEP = 20


@dataclass(frozen=True)
class Bar:
    name: str
    inception: Decimal      # percentage points, rounded half up once to one place
    ytd: Decimal


def _pct(value: Any) -> Optional[Decimal]:
    return round_half_up(value, 1) if is_number(value) else None


def bars_of(reits: dict[str, Any]) -> tuple[list[Bar], list[str]]:
    """(the bars, the reasons a REIT has none): a row needs both figures."""
    bars, why = [], []
    for r in reits.get("rows", []):
        inception, ytd = _pct(r.get("inception_gain_pct")), _pct(r.get("ytd_pct"))
        if inception is None:
            why.append(f"{r['name']} has no unit price in the {reits.get('as_of')} summary")
        elif ytd is None:
            why.append(f"{r['name']} has no year-start price to work its year-to-date change from")
        else:
            bars.append(Bar(r["name"], inception, ytd))
    return bars, why


def _label(value: Decimal) -> str:
    return fmt_value(value, PCT, 1)


def y_axis(bars: list[Bar]) -> tuple[int, int, list[int]]:
    """(bottom, top, ticks): whole steps of 20 that hold every bar with one step of room, 0 always inside."""
    values = [float(v) for b in bars for v in (b.inception, b.ytd)] + [0.0]
    low, high = min(values), max(values)
    bottom = -((int(-low // Y_STEP) + 1) * Y_STEP) if low < 0 else 0
    top = (int(high // Y_STEP) + 1) * Y_STEP
    return bottom, top, list(range(bottom, top + 1, Y_STEP))


def figure(bars: list[Bar], year: int) -> Figure:
    font = chart_font()
    text = {"fontfamily": font, "fontsize": theme.CHART_TEXT_PT, "fontweight": "bold", "color": theme.CHART_TEXT}
    fig = Figure(figsize=(WIDTH_IN, HEIGHT_IN), dpi=DPI)
    canvas = FigureCanvasAgg(fig)
    fig.subplots_adjust(left=0.08, right=0.97, top=0.86, bottom=0.27)
    title_block(fig, canvas, f"{theme.CHART_TITLE_PREFIX}Kenya USP REITs: Inception vs. {year} YTD Performance (%)", font)
    ax = fig.add_subplot()
    bottom, top, marks = y_axis(bars)
    ax.set_ylim(bottom, top)
    width = 0.3
    for i, b in enumerate(bars):
        for dx, value, color in ((-width / 2, b.inception, theme.GREEN), (width / 2, b.ytd, theme.YELLOW)):
            v = float(value)
            ax.bar(i + dx, v, width=width, color=color)
            ax.annotate(_label(value), (i + dx, v), xytext=(0, 3 if v >= 0 else -3), textcoords="offset points",
                        ha="center", va="bottom" if v >= 0 else "top", **text)
    ax.axhline(0, color=theme.CHART_AXIS_LINE, linewidth=0.8)
    ax.set_xticks(range(len(bars)), labels=[b.name for b in bars], **text)
    ax.tick_params(axis="x", length=0, pad=12)
    ax.set_yticks(marks, labels=[f"{v:.1f}%" for v in marks], **text)
    ax.tick_params(axis="y", color=theme.CHART_AXIS_LINE)
    ax.set_ylabel("Return (%)", **text)
    ax.set_xlabel("REIT Security", labelpad=8, **text)
    for side in ("top", "right", "bottom"):
        ax.spines[side].set_visible(False)
    ax.spines["left"].set_color(theme.CHART_AXIS_LINE)
    fig.legend(handles=[Patch(color=theme.GREEN, label="Inception Gain / (Loss)"), Patch(color=theme.YELLOW, label=f"{year} YTD Performance")],
               loc="lower center", ncol=2, frameon=False, prop={"family": font, "size": theme.CHART_TEXT_PT, "weight": "bold"})
    return fig


def render_png(bars: list[Bar], year: int) -> bytes:
    out = io.BytesIO()
    figure(bars, year).savefig(out, format="png", dpi=DPI, metadata={"Software": None})
    return out.getvalue()


def series_file(bars: list[Bar], reits: dict[str, Any], week_ending: date) -> bytes:
    """Every bar with the prices it was worked out from: what the chart was drawn from."""
    rows = {r["name"]: r for r in reits.get("rows", [])}
    return json.dumps({
        "chart_id": CHART_ID, "week_ending": week_ending.isoformat(), "origin": ORIGIN, "as_of": reits.get("as_of"),
        "source_url": reits.get("source_url"), "year_start_url": reits.get("ytd_url"), "unit": "pct",
        "bars": [{"reit": b.name, "inception_gain": str(b.inception), "ytd": str(b.ytd), "price": rows[b.name].get("price"),
                  "year_start_price": rows[b.name].get("ytd_base_price")} for b in bars],
    }, sort_keys=True, separators=(",", ":")).encode("utf-8")


def reit_chart_block(reits: dict[str, Any], week_ending: date) -> tuple[dict[str, Any], dict[str, dict[str, bytes]]]:
    """The chart's block, and its files when it is drawn ({CHART_ID: {"png", "json"}})."""
    bid = f"chart_{CHART_ID}"
    subject = lambda key: f"{bid}#{key}"   # noqa: E731
    bars, why = bars_of(reits)
    expected = len(reits.get("rows", []))
    checks: dict[str, list[dict[str, Any]]] = {"point": [], "average": [], FRESHNESS: [], DEFECTS: []}
    defects: list[dict[str, Any]] = []
    if not bars or why:
        message = "; ".join(why) or "No REIT rows were read from NSE's summary"
        defects.append({"kind": "series_defect", "message": f"{message}. Nothing was estimated.", "cells": [], "blocking": True})
    drawn = bool(bars) and not why and len(bars) == expected
    as_of = reits.get("as_of")
    try:
        newest = date.fromisoformat(as_of) if as_of else None
    except ValueError:
        newest = None
    if drawn and newest is not None and newest < week_ending - timedelta(days=STALE_AFTER_DAYS):
        checks[FRESHNESS].append(_flag(STALE_FLAG, subject(FRESHNESS),
                                       f"The newest NSE summary is dated {newest.isoformat()}, not the week's Friday "
                                       f"{week_ending.isoformat()}, so the bars may be a week old."))
    base_as_of = reits.get("ytd_base_as_of")
    try:
        base_day = date.fromisoformat(base_as_of) if base_as_of else None
    except ValueError:
        base_day = None
    year_end = date(week_ending.year - 1, 12, 31)
    if drawn and base_day is not None and (year_end - base_day).days > 7:
        checks[FRESHNESS].append(_flag(STALE_FLAG, subject("base"),
                                       f"The year-start prices are from NSE's summary dated {base_day.isoformat()}, the last published "
                                       f"for {year_end.year}, not from {year_end.isoformat()}: the year-to-date bars run from that date. "
                                       "Check them against the team's year-open prices."))
    if not drawn:
        checks[DEFECTS].append(_flag(SERIES_DEFECT_FLAG, subject(DEFECTS), defects[0]["message"] + " This stops the chart from being drawn."))
    year = week_ending.year
    png = render_png(bars, year) if drawn else None
    series_json = series_file(bars, reits, week_ending) if drawn else None
    block = {
        "kind": "chart", "id": bid, "chart_id": CHART_ID, "title": TITLE, "caption": CAPTION, "sector": "reits",
        "status": "drawn" if drawn else "not_drawn", "unit": "pct", "origin": ORIGIN, "reason": None, "unblock": None,
        "source": {"origin": ORIGIN, "name": f"NSE USP (Ibuka) weekly summary as at {as_of}", "provenance": PROVENANCE, "line": SOURCE_LINE,
                   "url": reits.get("source_url")},
        "points": len(bars) * 2, "window": None, "newest_date": as_of, "ytd_base_as_of": base_as_of,
        "reit_bars": [{"reit": b.name, "inception_gain": _label(b.inception), "ytd": _label(b.ytd)} for b in bars],
        "last_value": None, "average": None, "stated": None,
        "png_sha256": sha256(png) if png else None, "series_sha256": sha256(series_json) if series_json else None,
        "alt": (f"{CAPTION}. Bar chart of {', '.join(f'{b.name} {_label(b.inception)} since inception and {_label(b.ytd)} year to date' for b in bars)}."
                if drawn else None),
        "defects": defects, "checks": checks,
    }
    return block, ({CHART_ID: {"png": png, "json": series_json}} if drawn else {})


def reit_parts(b: dict[str, Any]) -> list[Part]:
    """The review items of a drawn REITs chart, each with the status it has when no flag points at it."""
    title = b["title"]
    shown = "; ".join(f"{x['reit']} {x['inception_gain']} and {x['ytd']}" for x in b["reit_bars"])
    return [
        Part(FRESHNESS, f"{title}: NSE summary dated {b['newest_date']}", CLEAN, None),
        Part(SOURCE, f"{title}: where the bars come from", NOT_AUTO_VERIFIED,
             f"The bars are {PROVENANCE}: the gain from the Kshs 20.0 inception price and the change since the last summary of the year "
             f"before, the same figures the REITs paragraph prints for the inception gain. Plotted (inception gain, then year to date): "
             f"{shown}. No second source checks them."),
    ]
