"""Fixed Income in the Cytonn Monthly (stage 2).

The Monthly's Fixed Income section is the weekly's, for the Friday before the Sunday the Monthly goes out (``monthly_week_ending``:
Friday 4 Dec 2026 for the November Monthly), with the month's own parts added.  The July 2026 Monthly (read 2 Dec 2026, pages 1 to 15)
repeats the weekly's T-bill, money market (chart and fund table), liquidity, Eurobond and shilling parts for that Friday, and the same
three T-bill charts.  So this builder runs the weekly Fixed Income builder for that Friday and keeps what the Monthly prints:

* kept as the weekly builds them: the T-bill auction part and its three charts, the T-bond results, the money market paragraph with its
  chart and fund table, liquidity with the interbank chart, the Eurobonds, the shilling and the import cover chart;
* left out: the bidding range (the weekly's own recommendation), and the weekly's drafted highlights (the Monthly has its own);
* added as explicit stubs, each with why and what would unblock it: the month's T-bill and T-bond averages and the two-month Bond
  Issuances table, the secondary bond market, the month's inflation highlight, the Monetary Policy Committee note and the Notable
  Monthly Highlights.

Nothing is filled in.  A weekly input that is missing leaves its part unavailable exactly as it does in the weekly.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable, Optional

from cytonn_weekly.charts import store as chart_store
from cytonn_weekly.report_types import MONTHLY, monthly_week_ending, normalize_period, period_window
from cytonn_weekly.review.blocks import unavailable_block
from cytonn_weekly.review.model import CoordinatorReview

SECTION = "fixed_income"
DROPPED = ("bidding_range", "inflation_projection", "mpc", "chart_cbr", "fuel_prices")      # the weekly's own parts the Monthly does not print


def no_highlights(briefs: Any, target: int, **kwargs: Any) -> dict[str, Any]:
    """Stands in for the weekly's drafted highlights, which the Monthly does not print: nothing is searched and no model is called."""
    window = kwargs.get("window") or (date.today() - timedelta(days=6), date.today())
    return {"week_start": window[0].isoformat(), "week_end": window[1].isoformat(), "pieces": [], "shortfall": 0, "warnings": []}


def stubs(period: str) -> dict[str, dict[str, Any]]:
    """The month's parts the tool cannot produce yet, each an unavailable block the analyst acknowledges."""
    start, end = period_window(MONTHLY, period)
    month = f"{end:%B %Y}"
    return {
        "monthly_tbills": unavailable_block(
            "monthly_tbills", f"T-bills over {month} (the month's paragraphs)",
            f"The month's T-bill paragraphs (oversubscription, the month's average yields by tenor) are not built: the rule for the "
            f"month's average subscription rate and which auctions count for the month are not confirmed.",
            "The fixed income team confirming how the month's subscription rate and average yields are taken (auction or value date)."),
        "monthly_tbonds": unavailable_block(
            "monthly_tbonds", f"T-bonds in {month} (the month's paragraphs and the Bond Issuances table)",
            f"The two-month Bond Issuances table ({start - timedelta(days=1):%B} and {month}) and the month's bond paragraphs are not "
            f"built for the Monthly, although the Markets Reviews' Bond Issuances table can already be drawn for any start and end date.",
            "The team confirming the Monthly's table (which two months, whether switches and tap sales are listed and counted)."),
        "secondary_market": unavailable_block(
            "secondary_market", "Secondary Bond Market (yield curve and turnover)",
            "The secondary bond market figures (the yield curve chart and the month's turnover) have no source the tool can read.",
            "The team naming the publication the secondary market figures come from."),
        "monthly_inflation": unavailable_block(
            "monthly_inflation", f"{month} Inflation Highlight",
            f"The month's inflation highlight (the CPI sentence, the Major Inflation Changes table and the five-year inflation chart) "
            f"is not built for the Monthly, although the reader for KNBS's CPI release exists.",
            f"Draft again once KNBS has released the {month} CPI and the team confirms which table the Monthly prints."),
        "mpc_note": unavailable_block(
            "mpc_note", "Monetary Policy Committee meeting note",
            "The note on the next MPC meeting is the analysts' own writing: its expectation for the Central Bank Rate is a judgement.",
            "The analysts writing it; the tool does not."),
        "notable_highlights": unavailable_block(
            "notable_highlights", "Notable Monthly Highlights",
            "The month's notable items (fuel prices, National Treasury revenue, PMI and others) each point to a Cytonn Weekly issue and "
            "are not drafted for the Monthly.",
            "The tool drafting them from the month's weekly issues, once the team confirms which items qualify."),
    }


def assemble(weekly_blocks: list[dict[str, Any]], period: str) -> list[dict[str, Any]]:
    """The Monthly's blocks: the weekly's, less what the Monthly does not print, with the month's stubs in their places."""
    new = stubs(period)
    kept = [b for b in weekly_blocks if b.get("id") not in DROPPED and not str(b.get("id", "")).startswith("highlight_")]
    out: list[dict[str, Any]] = []
    placed: set[str] = set()
    past_tbills = False
    for b in kept:
        bid = str(b.get("id", ""))
        if bid == "tbills" and "monthly_tbills" not in placed:
            out.append(new["monthly_tbills"])
            placed.add("monthly_tbills")
        elif past_tbills and b.get("kind") != "chart" and bid != "tbills" and "monthly_tbonds" not in placed:
            out.append(new["monthly_tbonds"])      # before the weekly's first T-bond part, after the T-bill charts
            placed.add("monthly_tbonds")
        if bid == "money_market" and "secondary_market" not in placed:
            for key in ("monthly_tbonds", "secondary_market"):
                if key not in placed:
                    out.append(new[key])
                    placed.add(key)
        if bid == "tbills":
            past_tbills = True
        out.append(b)
    for key in ("monthly_tbonds", "secondary_market"):        # a weekly with no money market part: they still print
        if key not in placed:
            out.append(new[key])
    out += [new["monthly_inflation"], new["mpc_note"], new["notable_highlights"]]
    return out


def build_monthly_fixed_income_review(
    period: str,
    *,
    on_event: Optional[Any] = None,
    inputs_root: Optional[Any] = None,
    today: Optional[date] = None,
    weekly_build: Optional[Callable[..., CoordinatorReview]] = None,
) -> CoordinatorReview:
    """The Monthly's Fixed Income review for ``period`` ("Nov'2026").  ``weekly_build`` stands in for the weekly builder (tests)."""
    from cytonn_weekly.fixed_income import weekly

    period = normalize_period(MONTHLY, period)
    start, end = period_window(MONTHLY, period)
    friday = monthly_week_ending(period)
    build = weekly_build or weekly.build_fixed_income_review
    kwargs: dict[str, Any] = {"week_ending": friday, "draft": no_highlights, "tbill_chart": True}
    if on_event is not None:
        kwargs["on_event"] = on_event
    if inputs_root is not None:
        kwargs["inputs_root"] = inputs_root
    if today is not None:
        kwargs["today"] = today
    base = build(**kwargs)
    content = dict(base.section)
    blocks = assemble(list(content["blocks"]), period)
    notes = [f"The Monthly's weekly parts are those of the week ending {friday:%A %d %B %Y}, the Friday before it goes out."]
    content.update({
        "report_type": MONTHLY, "period": period, "period_start": start.isoformat(), "period_end": end.isoformat(),
        "blocks": weekly.numbered(blocks), "pieces_found": 0, "pieces_expected": 0, "shortfall": 0,
        "warnings": notes + list(content.get("warnings") or []),
        "summary": weekly.compose_summary(blocks),
        "chart_notes": list(weekly.CHARTS), "chart_after": weekly.CHART_AFTER,     # the Central Bank Rate chart goes with the decision
    })
    weekly.report_blocks(on_event, content)
    review = weekly.build_review(content, weekly.check_section(content, on_event))
    review.report_type, review.period = MONTHLY, period
    chart_store.attach(review, {k: v for k, v in chart_store.attached(base).items() if k != chart_store.CBR_ID})   # written under the run id once the review is saved
    return review
