"""The money market fund ranking as a one-page PDF: the shilling table and the USD table, nothing else.

The look is the team's sheet "MMF Ranking 3rd December 2026" (sample data): a green title bar "Money Market Fund Yield for Fund
Managers as published on dd/mm/yyyy", the header "Rank | Fund Manager | Effective Annual Rate", one row a fund with the rate to two
decimals and a percent sign, Cytonn's own fund's row filled yellow, then the same again for the USD funds.  No sentence, no outlook, no
chart.  Every fund and rate is the analyst's (typed, read from the page and confirmed, or the workbook's): nothing is added or
estimated here.  A rate only places a row; the number printed is rounded half up from the Decimal.  Ranking: highest rate first, equal
rates share a rank (1, 2, 2, 4) as the weekly's fund table does (``rank_mmf_yields``).
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Optional

from matplotlib.backends.backend_pdf import FigureCanvasPdf
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle

from cytonn_weekly.charts import draw
from cytonn_weekly.common import report_theme as theme
from cytonn_weekly.common.formatting import round_half_up

TITLE = "Money Market Fund Yield for Fund Managers as published on {when}"
USD_TITLE = "USD Money Market Fund Yield for Fund Managers as published on {when}"
HEADER = ("Rank", "Fund Manager", "Effective Annual Rate")
LOW, HIGH = Decimal("0"), Decimal("40")      # a rate outside this is refused (percent)

PAGE_IN = (8.5, 11.0)                        # Letter, as the team's sheet
ROW_IN = 0.1655                              # one row's height; 34 + 14 funds and 5 bars fit one page
LEFT_IN, RIGHT_IN, TOP_IN = 0.55, 0.55, 0.75
RANK_X, FUND_X, RATE_X = 0.02, 0.10, 0.98    # fractions of the table's width; the rate is right-aligned
BORDER = "#000000"


class RankingError(ValueError):
    """The ranking cannot be drawn: the message says why, in words for the analyst."""


@dataclass(frozen=True)
class Fund:
    name: str
    rate: Decimal      # percent, e.g. Decimal("11.09")


def to_funds(rows: Iterable[dict[str, Any]], what: str) -> list[Fund]:
    """Rows of {"fund": name, "rate": number or text} -> funds; RankingError on a blank name, a rate that is not a number or out of range."""
    funds: list[Fund] = []
    for i, row in enumerate(rows, 1):
        name = " ".join(str(row.get("fund", "")).split())
        if not name:
            raise RankingError(f"{what}: row {i} has no fund name.")
        raw = row.get("rate")
        try:
            rate = raw if isinstance(raw, Decimal) else Decimal(repr(raw) if isinstance(raw, float) else str(raw).strip().rstrip("%"))
        except (InvalidOperation, ValueError):
            raise RankingError(f"{what}: {name} has a rate that is not a number ({raw!r}).") from None
        if not rate.is_finite() or not LOW < rate < HIGH:
            raise RankingError(f"{what}: {name} has a rate of {raw}%, outside the {LOW} to {HIGH}% range.")
        funds.append(Fund(name, rate))
    names = [f.name.casefold() for f in funds]
    dup = sorted({f.name for f in funds if names.count(f.name.casefold()) > 1})
    if dup:
        raise RankingError(f"{what}: {', '.join(dup)} appear more than once.")
    return funds


def rank(funds: list[Fund]) -> list[tuple[str, str, str]]:
    """(rank, fund, rate as printed) highest first; funds with the same printed rate to two decimals share a rank, as the page prints them."""
    shown = [(f.name, round_half_up(f.rate, 2)) for f in funds]
    ordered = sorted(shown, key=lambda s: (-s[1], s[0]))   # sorted on the printed figure, so the printed order never contradicts the ranks
    rows, place = [], 0
    for i, (name, rate) in enumerate(ordered):
        if i == 0 or rate != ordered[i - 1][1]:
            place = i + 1
        rows.append((str(place), name, f"{rate}%"))
    return rows


def is_cytonn(name: str) -> bool:
    return name.strip().casefold().startswith(theme.CYTONN_ROW_PREFIX.casefold())


def render_pdf(shilling: list[dict[str, Any]], usd: Optional[list[dict[str, Any]]] = None, published: Optional[date] = None) -> bytes:
    """The one-page PDF.  ``shilling`` is required; ``usd`` is left off the page when empty or None.  RankingError when it cannot be drawn."""
    if published is None:
        raise RankingError("The ranking needs the date the table was published.")
    when = published.strftime("%d/%m/%Y")
    tables = [(TITLE.format(when=when), rank(_need(to_funds(shilling, "Shilling funds"), "shilling")))]
    if usd:
        tables.append((USD_TITLE.format(when=when), rank(to_funds(usd, "USD funds"))))
    rows = sum(len(t[1]) + 2 for t in tables)
    if rows * ROW_IN + TOP_IN + 0.5 > PAGE_IN[1]:
        raise RankingError(f"{rows} rows do not fit one page.")

    font = draw.chart_font()
    fig = Figure(figsize=PAGE_IN, dpi=100)
    FigureCanvasPdf(fig)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(0, PAGE_IN[0])
    ax.set_ylim(PAGE_IN[1], 0)
    ax.axis("off")
    width = PAGE_IN[0] - LEFT_IN - RIGHT_IN
    y = TOP_IN
    top = y
    for title, body in tables:
        y = _table(ax, font, y, width, title, body)
    ax.add_patch(Rectangle((LEFT_IN, top), width, y - top, fill=False, edgecolor=BORDER, linewidth=0.8))
    out = io.BytesIO()
    fig.savefig(out, format="pdf", metadata={"Creator": None, "Producer": None, "Title": TITLE.format(when=when)})
    return out.getvalue()


def _need(funds: list[Fund], what: str) -> list[Fund]:
    if not funds:
        raise RankingError(f"There are no {what} funds to rank.")
    return funds


def _table(ax: Any, font: str, y: float, width: float, title: str, body: list[tuple[str, str, str]]) -> float:
    """Draw one table from ``y`` down; return the y under its last row."""
    text = {"fontfamily": font, "fontsize": theme.TABLE_TEXT_PT, "va": "center"}
    ax.add_patch(Rectangle((LEFT_IN, y), width, ROW_IN, facecolor=theme.GREEN, edgecolor=BORDER, linewidth=0.5))
    ax.text(LEFT_IN + width / 2, y + ROW_IN / 2, title, ha="center", color=theme.WHITE, fontweight="bold", **text)
    y += ROW_IN
    ax.add_patch(Rectangle((LEFT_IN, y), width, ROW_IN, facecolor=theme.GREEN, edgecolor="none"))
    for label, x, ha in zip(HEADER, (RANK_X, FUND_X, RATE_X), ("left", "left", "right")):
        ax.text(LEFT_IN + x * width, y + ROW_IN / 2, label, ha=ha, color=theme.WHITE, fontweight="bold", **text)
    y += ROW_IN
    for place, name, rate in body:
        if is_cytonn(name):
            ax.add_patch(Rectangle((LEFT_IN, y), width, ROW_IN, facecolor=theme.YELLOW, edgecolor="none"))
        ax.text(LEFT_IN + (RANK_X + 0.03) * width, y + ROW_IN / 2, place, ha="center", color=theme.BLACK, **text)
        ax.text(LEFT_IN + FUND_X * width, y + ROW_IN / 2, name, ha="left", color=theme.BLACK, **text)
        ax.text(LEFT_IN + RATE_X * width, y + ROW_IN / 2, rate, ha="right", color=theme.BLACK, **text)
        y += ROW_IN
    return y
