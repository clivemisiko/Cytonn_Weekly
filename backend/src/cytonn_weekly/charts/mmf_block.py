"""The money-market chart: five bars, drawn from the figures the Money Market Performance paragraph already quotes.

Unlike the other drawn charts it has no history behind it.  Its bars are this week's Cytonn Money Market Fund yield, the Top 5
average, the 364-day and 91-day T-bill yields and the 3-month bank placements rate, each taken from the figure of the paragraph
(``figs`` in ``money_market_blocks``), so the picture and the sentence cannot disagree.  Nothing is added, estimated or filled in: a
chart whose five figures are not all there is not drawn, and the Word file keeps the placeholder for the team's own chart.

The block has the shape of a store chart's (``origin`` is ``"store"``, one single-point line a bar), so the review screen, the
review items, the team's-own-chart choice, the chart files and the Word export take it unchanged.  What differs: the caption of this
chart is a note for the team ("uncaptioned chart under ..."), so the export must not print it (``print_caption`` is False).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Optional

from cytonn_weekly.charts.block import AVERAGE, DEFECTS, FRESHNESS, POINT, SOURCE, Part
from cytonn_weekly.charts.store import sha256
from cytonn_weekly.common.formatting import round_half_up
from cytonn_weekly.review.model import CLEAN, NOT_AUTO_VERIFIED

MMF_ID = "money_market"
NAME = "Money Market Performance"
TITLE = "Money market performance chart"
CAPTION = "Money market yields (uncaptioned chart under the Money Market Performance paragraph)"
PROVENANCE = "from the analysts' typed inputs and CBK's published results, not verified"
LINE = "From the analysts' typed inputs and CBK's published results, not verified."
LOW, HIGH = Decimal("1"), Decimal("40")      # the form's own range for a rate (percent)


@dataclass(frozen=True)
class MmfBar:
    """One bar: the figure's key in the paragraph, its label under the axis, its value in percent and where it comes from."""

    key: str
    label: str            # the axis label, with the line break the published chart has
    name: str             # the same, on one line, for the review
    value: Decimal
    basis: str
    in_text: str          # the figure as the paragraph prints it


BARS = (
    ("cmmf", "Cytonn Money\nMarket Fund", "Cytonn Money Market Fund",
     "the Cytonn row of the money market fund table (typed, or from the uploaded workbook)"),
    ("top5", "Average of Top 5\nMoney Market Funds", "Average of Top 5 Money Market Funds",
     "worked out by the tool: the mean of the five highest rates in the fund table"),
    ("yield_364", "364-Day T-bill", "364-day T-bill",
     "this week's auction yield, from CBK's weekly bulletin and auction results"),
    ("placements", "3-Months Bank\nPlacements", "3-month bank placements",
     "typed on the form (rates offered by various banks); no public source"),
    ("yield_91", "91-Day T-bill", "91-day T-bill",
     "this week's auction yield, from CBK's weekly bulletin and auction results"),
)


def bars_from(figures: list[dict[str, Any]]) -> tuple[Optional[list[MmfBar]], Optional[str]]:
    """The five bars from the paragraph's figures (``Figures.items``), in the published order,, or ``(None, why)`` when one is missing or implausible."""
    by_key = {f["key"]: f for f in figures}
    missing = [name for key, _, name, _ in BARS if key not in by_key]
    if missing:
        return None, "the paragraph has no figure for " + ", ".join(missing)
    out = []
    for key, label, name, basis in BARS:
        value = Decimal(repr(by_key[key]["value"]))
        if not LOW <= value <= HIGH:
            return None, f"the figure for {name} ({value}%) is outside {LOW}% to {HIGH}%"
        out.append(MmfBar(key, label, name, value, basis, str(by_key[key]["display"])))
    # Cytonn's fund first, then the rest highest first, ties in BARS order: #49.2026 puts placements (9.0) before a 364-day yield of
    # 8.98, and #46 and #48 the 364-day first when it is at or above placements.
    return out[:1] + sorted(out[1:], key=lambda b: -b.value), None


def shown(value: Decimal) -> str:
    """A bar's value as the chart prints it: one decimal and a percent sign, rounded half up."""
    return f"{round_half_up(value, 1):.1f}%"


def series_file(bars: list[MmfBar], week_ending: date) -> bytes:
    """What the chart was drawn from: each bar's value, where it comes from and the figure the paragraph prints."""
    return json.dumps({
        "chart_id": MMF_ID, "week_ending": week_ending.isoformat(), "origin": "typed_and_cbk", "key": "money_market.week",
        "unit": "pct",
        "lines": [{"subject": b.name, "points": [[week_ending.isoformat(), str(b.value), b.basis, shown(b.value)]]} for b in bars],
        "defects": [], "bars": [], "groups": [],
    }, sort_keys=True, separators=(",", ":")).encode("utf-8")


def alt_text(bars: list[MmfBar]) -> str:
    return ("Bar chart of money market performance: " + ", ".join(f"{b.name} {shown(b.value)}" for b in bars) + ".")


def chart_block(bars: list[MmfBar], week_ending: date, png: bytes, series_json: bytes) -> dict[str, Any]:
    day = week_ending.isoformat()
    bid = f"chart_{MMF_ID}"
    return {
        "kind": "chart", "id": bid, "chart_id": MMF_ID, "title": TITLE, "caption": CAPTION, "print_caption": False,
        "status": "drawn", "unit": "pct", "origin": "store", "reason": None, "unblock": None,
        "source": {"origin": "store", "key": "money_market.week", "name": "the paragraph's figures", "provenance": PROVENANCE,
                   "line": LINE, "export_line": "Source: CBK", "what": "a figure of this week's Money Market Performance paragraph"},
        "points": len(bars), "window": {"years": 0, "first": day, "last": day, "points": 1}, "newest_date": day,
        "lines": [{"subject": b.name, "points": 1, "first": day, "last": day,
                   "latest": {"display": shown(b.value), "value": str(b.value), "source": b.basis}} for b in bars],
        "bars": [], "groups": [], "last_value": None, "average": None, "stated": None,
        "png_sha256": sha256(png), "series_sha256": sha256(series_json), "alt": alt_text(bars), "defects": [],
        "checks": {POINT: [], AVERAGE: [], FRESHNESS: [], DEFECTS: []},
    }


def parts(b: dict[str, Any]) -> list[Part]:
    """The review items of the drawn chart.  No flag can point at them: the chart is only drawn when every figure is there."""
    title = b["title"]
    listed = "; ".join(f"{l['subject']} {l['latest']['display']} ({l['latest']['source']})" for l in b["lines"])
    return [
        Part(AVERAGE, f"{title}: the five bars", NOT_AUTO_VERIFIED,
             f"Each bar is the figure the Money Market Performance paragraph quotes, shown to one decimal and rounded half up "
             f"(the paragraph prints the Top 5 average to two). Check them against the paragraph and the fund table. {listed}. "
             "The axis follows the published chart's pattern (steps of 2 from an odd number below the lowest bar), which is inferred "
             "from one issue."),
        Part(SOURCE, f"{title}: where the figures come from", NOT_AUTO_VERIFIED,
             f"{LINE} Two bars rest on typed inputs (the Cytonn fund and the bank placements) and the Top 5 average is worked out "
             "from the typed fund table; the T-bill bars come from CBK. No second source checks the typed figures."),
    ]


def build(figures: list[dict[str, Any]], week_ending: date) -> tuple[Optional[dict[str, Any]], dict[str, bytes], Optional[str]]:
    """(block, files, why): the drawn chart's block and its files ({"png", "json"}), or ``(None, {}, why)`` when it cannot be drawn."""
    bars, why = bars_from(figures)
    if bars is None:
        return None, {}, why
    from cytonn_weekly.charts import draw_mmf     # matplotlib loads only when a chart is drawn
    png, series_json = draw_mmf.render_png(bars), series_file(bars, week_ending)
    return chart_block(bars, week_ending, png, series_json), {"png": png, "json": series_json}, None
