"""The weekly Fixed Income section, in the real issue's order.

Read from #38.2026 (cytonnreport.com id 891) and the Q3'2026 review's weekly paragraphs
(id 892), 2026-10-09.  In order:

1. "Money Markets, T-Bills Primary Auction": subscription overall and by tenor against the
   previous week, acceptance, and each tenor's yield with its change in bps.
2. "T-Bonds Primary Market": the week's auction results from CBK, and the analysts'
   recommended bidding range (their own call; the tool never proposes one).
3. "Money Market Performance": 3-month bank placements, the 91-day and 364-day yields, the
   Cytonn Money Market Fund and the Top 5 funds' average, then the ranked fund table.
4. "Liquidity": the average interbank rate and volumes, Friday to Thursday.
5. "Kenya Eurobonds": the week's biggest mover and the performance table.
6. "Kenya Shilling": the week (Friday to Friday), the year to date, what supports the
   shilling (remittances, reserves) and what pressures it (carried forward), and the
   week's change in reserves.
7. "Weekly Highlights": cited narrative, drafted like every other section's.
8. The closing paragraph: the net domestic borrowing sentence, worked out from CBK's auction
   results of the fiscal year (fixed_income/net_borrowing.py), and the rest of the outlook
   carried forward from the previous issue.

Sources: the CBK Weekly Bulletin (Tables 2, 3, 4, 6) and CBK's own auction results and
daily rate table, which are published; the fixed income workbook, which is typed by the
analysts; the NSE yield curve.  KCB's reports are not used: they cover NSE equities only.

Every figure is worked out here from those inputs and recorded with them
(common/computed.py), so the checker works each one out again.  A figure that rests on a
typed workbook cell is "analyst input", never clean.  Where an input is missing the part is
an ``unavailable`` block that names what is missing; no number is ever filled in.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Callable, Optional

from cytonn_weekly.common.computed import (
    ANALYST,
    BPS,
    PLAIN,
    PLAIN_PCT,
    carried_block,
    computed_block,
    evaluate,
    pct_change,
    ratio_pct,
)
from cytonn_weekly.common.formatting import NUMBER, PCT, TEXT, round_half_up
from cytonn_weekly.review.blocks import (
    build_review,
    check_section,
    narrative_block,
    numbered,
    supplied_block,
    table_block,
    unavailable_block,
)
from cytonn_weekly.common.run_events import Observer, report_blocks
from cytonn_weekly.charts.store import attach as attach_chart_files
from cytonn_weekly.review.model import CoordinatorReview
from cytonn_weekly.fixed_income import brent as brent_prices
from cytonn_weekly.fixed_income import cbk_auctions, epra_prices, mpc, net_borrowing, tbond_prospectus
from cytonn_weekly.drafting.base import IN_THE_WEEK, NarrativeBrief, NarrativeProvider
from cytonn_weekly.drafting.drafter import draft_pieces
from cytonn_weekly.weekly import analyst, cbk_bulletin, cbk_rates, fi_workbook, previous_issue
from cytonn_weekly.weekly.inputs import CBK_BULLETIN, WeeklyInputs, store
from cytonn_weekly.weekly.prose import (
    Figures,
    direction,
    fetch_week_bulletin,
    join_names,
    ordinal_word,
    source_notice,
    published,
    scanned,
    second_reading,
    try_fetch,
    typed,
    typed_second,
    typed_source,
)
from cytonn_weekly.weekly.week import Week, ordinal, table_date, week_for
from cytonn_weekly.weekly.workbook import WorkbookError

SECTION = "fixed_income"
TITLE = "Fixed Income"
N_HIGHLIGHTS = 2
WB = fi_workbook.SOURCE_NAME
TENORS = cbk_bulletin.TENORS

SUBSECTIONS = ("Money Markets, T-Bills Primary Auction:", "T-Bonds Primary Market:", "Money Market Performance:",
               "Liquidity:", "Kenya Eurobonds:", "Kenya Shilling:", "Weekly Highlights")
# The charts #38.2026 prints in this section (added by hand; the tool draws none).
CHARTS = (
    "The chart below shows the yield growth rate for the 91-day paper over the last year",
    "The chart below shows the performance of the 91-day, 182-day and 364-day papers over the last two years",
    "The chart below compares the overall average T-bill subscription rates obtained in 2023, 2024, 2025 and 2026 Year-to-date (YTD)",
    "Money market yields (uncaptioned chart under the Money Market Performance paragraph)",
    "The chart below shows the interbank rates in the market over the years",
    "The chart below summarizes the evolution of Kenya's months of import cover over the last two years",
)
CHART_REFERENCE = "Cytonn Weekly #38.2026"
# Where #38.2026 puts each chart: after which part of the section (the Word export marks the place).
CHART_AFTER = {"tbills": list(CHARTS[0:3]), "money_market": [CHARTS[3]], "liquidity": [CHARTS[4]], "shilling_support": [CHARTS[5]]}

UPLOAD = "Upload it under \"This week's inputs\" on the start screen and draft again."
NEED_BULLETIN = ("The CBK Weekly Bulletin for this week is not among this week's inputs and could not be fetched.",
                 f"The bulletin CBK publishes on the Friday. {UPLOAD}")

PLACEMENTS_FLAG = ("its source is unconfirmed: it was named as the CBK bulletin and then the NSE price list, and "
                   "neither carries it. Confirm the figure with the fixed income team")


# "Yields at Issue" is not in the workbook's issue list.  These are the yields in the Eurobond table of
# the October 2026 Cytonn Monthly, which agree with the workbook's first-day yields.  #46.2026 and other weekly issues print them
# one bond to the left (6.2, 10.4 and 9.9 under 2019, 2021 and 2024), so they are not the reference.  Keyed by
# (issue year, maturity year), never by the tenor label,
# which differs between the report and the workbook (the 2021 issue: "13-year" and "12-yr").  A yield
# typed under "Weekly analyst inputs" replaces the figure here, as an analyst input.
YIELDS_AT_ISSUE = {(2018, 2028): 7.3, (2018, 2048): 8.3, (2019, 2032): 7.9, (2021, 2034): 6.2, (2024, 2031): 10.4}
YIELDS_AT_ISSUE_SOURCE = "the Eurobond table of the October 2026 Cytonn Monthly"
# Amount issued (USD mn) and final maturity of each printed bond, used when neither the form nor the workbook gives them.
# Checked 2026-12-23: every row on africaneurobonds.com/learn/kenya, the 2034 maturity also on the London Stock Exchange's
# instrument pages ("6.300% AMTSNG NTS 23/01/34").
ISSUE_TERMS = {(2018, 2028): (1000, date(2028, 2, 28)), (2018, 2048): (1000, date(2048, 2, 28)),
               (2019, 2032): (1200, date(2032, 5, 22)), (2021, 2034): (1000, date(2034, 1, 23)),
               (2024, 2031): (1500, date(2031, 2, 16))}
# A maturity date the fixed income workbook is known to have wrong: the published one is used instead (settled 2026-12-24).
WRONG_MATURITIES = {(2021, 2034): date(2034, 6, 23)}
ISSUE_TERMS_SOURCE = "the bonds' published terms"
ISSUE_TERMS_URL = "https://www.africaneurobonds.com/learn/kenya/"
# The curve is described as it is printed: the 2028 bond is "the 10-year Eurobond issued in 2018".
EUROBOND_NAMES = {"2018_10y": "10-year Eurobond issued in 2018", "2018_30y": "30-year Eurobond issued in 2018",
                  "2019_12y": "12-year Eurobond issued in 2019", "2021_13y": "13-year Eurobond issued in 2021",
                  "2024_7y": "7-year Eurobond issued in 2024"}

BRIEFS: list[NarrativeBrief] = [
    NarrativeBrief(
        id="monetary", section=TITLE, label="Monetary policy and inflation",
        focus=("a Central Bank of Kenya monetary policy decision or statement, an inflation release from the Kenya "
               "National Bureau of Statistics, or a fuel price review by EPRA published in the week"),
        preferred_domains=("centralbank.go.ke", "knbs.or.ke", "epra.go.ke"), context=IN_THE_WEEK, dated_only=True,
    ),
    NarrativeBrief(
        id="fiscal", section=TITLE, label="Government borrowing and fiscal policy",
        focus=("a National Treasury, Parliament or IMF development on Kenya's budget, public debt, revenue collection "
               "or a sovereign credit rating action published in the week"),
        preferred_domains=("treasury.go.ke", "parliament.go.ke", "imf.org"), context=IN_THE_WEEK, dated_only=True,
    ),
    NarrativeBrief(
        id="markets", section=TITLE, label="Fixed income markets",
        focus=("a development in Kenya's government securities, corporate bond or money markets published in the "
               "week, such as a new issue, a buyback or a regulatory change"),
        preferred_domains=("centralbank.go.ke", "nse.co.ke", "cma.or.ke"), context=IN_THE_WEEK, dated_only=True,
    ),
]


def fetch_tbill_history(start: date, end: date, folder: Any) -> dict[str, Any]:
    return cbk_auctions.fetch_period_tbills(start, end, get=net_borrowing.ResultsCache(folder).get)


def fetch_tbond_history(start: date, end: date, folder: Any) -> dict[str, Any]:
    return cbk_auctions.fetch_period_tbonds(start, end, get=net_borrowing.ResultsCache(folder).get)


TBOND_HISTORY_DAYS = 400


@dataclass
class Fetchers:
    """Every network call the section makes, so tests can replace each one."""

    usd_rates: Callable[[], dict[date, float]] = cbk_rates.fetch_usd_rates
    bulletin: Callable[[date], tuple[bytes, str]] = cbk_bulletin.fetch_bulletin
    tbonds: Callable[[date, date], dict[str, Any]] = cbk_auctions.fetch_period_tbonds
    # the newest result file links CBK lists for "tbill" or "tbond", whatever they are called (the notice watcher's safety net)
    result_links: Callable[[str], list[str]] = lambda kind: cbk_auctions.list_result_links(kind)
    # every T-bill and T-bond result of the fiscal year so far, kept under the data folder (the net borrowing log)
    releases: Callable[[date, date, Any], dict[str, Any]] = net_borrowing.fetch_releases
    # the T-bill results files of two weeks, read through the same kept folder, when Table 4 lacks a tenor
    tbill_results: Callable[[date, date, Any], dict[str, Any]] = (
        lambda start, end, folder: cbk_auctions.fetch_period_tbills(start, end, get=net_borrowing.ResultsCache(folder).get))
    # the same files over the weeks before, to count how many in a row were oversubscribed
    tbill_streak: Callable[[date, date, Any], dict[str, Any]] = lambda start, end, folder: fetch_tbill_history(start, end, folder)
    # the T-bond results over the year before, to name the yield at the bond's last reopening
    tbond_history: Callable[[date, date, Any], dict[str, Any]] = lambda start, end, folder: fetch_tbond_history(start, end, folder)
    previous_issue: Callable[[date, Optional[str]], previous_issue.Issue] = (
        lambda day, ref: previous_issue.find_previous_issue(day, reference=ref))
    # Brent crude: the close on the Friday and the last close of the month before (Yahoo Finance)
    brent: Callable[[date], dict[str, Any]] = brent_prices.fetch_brent
    # CBK's treasury bond prospectuses whose period of sale opens in the week (start, end)
    prospectuses: Callable[[date, date], dict[str, Any]] = tbond_prospectus.fetch_prospectuses
    # the Monetary Policy Committee's decision taken in the week (start, end), from CBK's press release
    mpc: Callable[[date, date], dict[str, Any]] = mpc.fetch_decision
    # EPRA's pump prices for the cycle that starts on a day, and the cycle before, read from the scanned press releases
    fuel: Callable[[date, Any], dict[str, Any]] = epra_prices.fetch_prices
    # KNBS's Consumer Price Indices and Inflation Rates release of one month (the monthly report's reader)
    cpi: Callable[[date], dict[str, Any]] = lambda month: _fetch_cpi(month)


def _fetch_cpi(month: date) -> dict[str, Any]:
    from cytonn_weekly.periodic import kenya_macro   # imported here: periodic imports the review machinery this module is part of

    return kenya_macro.fetch_cpi(month)


def _missing(block_id: str, title: str, reason_unblock: tuple[str, str]) -> dict[str, Any]:
    return unavailable_block(block_id, title, *reason_unblock)


def _bulletin_src(table: int) -> str:
    return f"{cbk_bulletin.SOURCE_NAME}, Table {table}"


def _table_reason(bulletin: Optional[cbk_bulletin.Bulletin], table: str, otherwise: str) -> str:
    """Why a part that needs one bulletin table is unavailable: the table's own refusal when it was left out."""
    return (bulletin.unavailable.get(table) if bulletin is not None else None) or otherwise


def _target_from_workbook(target: Any) -> bool:
    """The target came from the workbook (WORKBOOK_TARGET), or was typed with the workbook's cell as its second reading."""
    return net_borrowing.WORKBOOK_TARGET and target is not None and (
        not analyst.is_typed(target) or getattr(target, "other", None) is not None)


def _typed_sources(inputs: WeeklyInputs, *cells: Any, workbook: bool = True) -> list[dict[str, Any]]:
    """The analysts' sources a part rests on: the workbook when one is uploaded, the form when a value was typed.
    ``workbook=False``: the part never reads the workbook (net borrowing, unless WORKBOOK_BORROWING), so it is not named."""
    names = [WB] if workbook and inputs.fi_book is not None else []
    if any(analyst.is_typed(c) and not getattr(c, "fetched", "") for c in cells):
        names.append(analyst.FORM)
    names += dict.fromkeys(c.fetched for c in cells if getattr(c, "fetched", ""))   # a table the tool fetched names its publisher
    return [{"name": n} for n in names]


# ---------------------------------------------------------------------------
# 1. T-bills
# ---------------------------------------------------------------------------

TBILL_RESULTS = "CBK T-bill auction results"


def _auction_rows(bulletin: cbk_bulletin.Bulletin, week: Week, fallback: Optional[tuple[dict, dict]] = None
                  ) -> Optional[tuple[dict[str, dict], dict[str, dict], list[str]]]:
    """(this week's row, the previous week's row) per tenor from Table 4, a tenor Table 4 lacks from ``fallback``
    (the results files, ``_results_rows``), and the tenors so filled; None if any tenor has neither."""
    this, prev, filled = {}, {}, []
    for tenor in TENORS:
        rows = bulletin.tbills.get(tenor) or []
        t = next((r for r in rows if week.monday <= r["date"] <= week.ending), None)
        p = next((r for r in rows if week.previous.monday <= r["date"] <= week.previous.ending), None)
        if (t is None or p is None) and fallback and tenor in fallback[0] and tenor in fallback[1]:
            t, p = fallback[0][tenor], fallback[1][tenor]
            filled.append(tenor)
        if t is None or p is None:
            return None
        this[tenor], prev[tenor] = t, p
    return this, prev, filled


def _missing_tenors(bulletin: cbk_bulletin.Bulletin, week: Week) -> list[str]:
    """The tenors Table 4 does not print for both this week and the previous week."""
    out = []
    for tenor in TENORS:
        rows = bulletin.tbills.get(tenor) or []
        if not (any(week.monday <= r["date"] <= week.ending for r in rows)
                and any(week.previous.monday <= r["date"] <= week.previous.ending for r in rows)):
            out.append(tenor)
    return out


def _mn(kes_bn: Optional[float]) -> Optional[float]:
    """Kshs bn as the results parser gives it, back to the Kshs mn Table 4 prints (exact: the parser divided by 1000)."""
    return None if kes_bn is None else float(Decimal(repr(kes_bn)) * 1000)


def _results_rows(results: Optional[dict[str, Any]], week: Week) -> tuple[dict[str, dict], dict[str, dict]]:
    """(this week's, the previous week's) rows per tenor from CBK's T-bill results files, in Table 4's shape and units.

    An auction is this week's when its value date falls in the week's value-date window (the Thursday auction
    settles the Monday after).  A tenor with a figure missing, or a file that could not be read, gives no row.
    """
    out: tuple[dict[str, dict], dict[str, dict]] = ({}, {})
    for auction in (results or {}).get("auctions") or []:
        if auction.get("error"):
            continue
        when = date.fromisoformat(auction["value_date"])
        for side, w in zip(out, (week, week.previous)):
            if not w.value_date_window[0] <= when <= w.value_date_window[1]:
                continue
            accepted = auction.get("accepted_kes_m") or {}
            for row in auction.get("rows") or []:
                values = {"bids": _mn(row.get("bids_kes_bn")), "offered": _mn(row.get("offered_kes_bn")),
                          "accepted": accepted.get(row["tenor"]), "rate": row.get("avg_rate_pct")}
                if row.get("error") is None and all(v is not None for v in values.values()):
                    side.setdefault(row["tenor"], {"date": when, **values,
                                                   "source": f"{TBILL_RESULTS}, value date {when.isoformat()}",
                                                   "url": auction.get("url")})
    return out


def tbill_notice(bulletin: Optional[cbk_bulletin.Bulletin], week: Week, rows: Optional[tuple],
                 results: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """The notice when Table 4 lacks a tenor: where its figures came from instead, or that they are missing."""
    if bulletin is None:
        return None
    missing = _missing_tenors(bulletin, week)
    if not missing:
        return None
    names = join_names(missing)
    if rows is not None and rows[2]:
        filled = rows[2]
        days = sorted({rows[0][t]["date"] for t in filled} | {rows[1][t]["date"] for t in filled})
        return source_notice(f"{join_names(filled)} T-bill figures", TBILL_RESULTS,
                             f"The {join_names(filled)} T-bill figures came from CBK's auction results files, because the "
                             "weekly bulletin table did not include them.", link=rows[0][filled[0]].get("url"), days=days)
    why = "could not be fetched" if results is None else "do not hold both this week's and the previous week's auction"
    return source_notice(f"{names} T-bill figures", TBILL_RESULTS,
                         f"The {names} T-bill figures are missing. The weekly bulletin table did not include them, and CBK's "
                         f"auction results files {why}.", level="warning")


def _tbill_inputs(bulletin: cbk_bulletin.Bulletin, week: Week, wb_tbills: Optional[dict[str, Any]],
                  rows: Optional[tuple] = None) -> Optional[dict[str, dict]]:
    rows = rows if rows is not None else _auction_rows(bulletin, week)
    if rows is None:
        return None
    this, prev = rows[0], rows[1]
    inputs: dict[str, dict] = {}
    for tenor in TENORS:
        n = tenor.split("-")[0]
        wb = (wb_tbills or {}).get(tenor) or {}
        src, psrc = this[tenor].get("source", _bulletin_src(4)), prev[tenor].get("source", _bulletin_src(4))
        inputs[f"bids_{n}"] = published(this[tenor]["bids"], src, second=typed_second(wb.get("bids"), WB), decimals=2)
        inputs[f"offered_{n}"] = published(this[tenor]["offered"], src, second=typed_second(wb.get("offered"), WB), decimals=2)
        inputs[f"accepted_{n}"] = published(this[tenor]["accepted"], src, second=typed_second(wb.get("accepted"), WB), decimals=2)
        inputs[f"rate_{n}"] = published(this[tenor]["rate"], src, second=typed_second(wb.get("rate"), WB, 100), decimals=3)
        inputs[f"prev_bids_{n}"] = published(prev[tenor]["bids"], psrc)
        inputs[f"prev_offered_{n}"] = published(prev[tenor]["offered"], psrc)
        inputs[f"prev_rate_{n}"] = published(prev[tenor]["rate"], psrc, second=typed_second(wb.get("previous_rate"), WB, 100),
                                             decimals=3)
    return inputs


def _tbill_sources(inputs: dict[str, dict]) -> list[dict[str, Any]]:
    """Table 4, and the results files when a tenor came from them."""
    used = [i["source"] for i in inputs.values() if i.get("source")]
    out = [{"name": _bulletin_src(4), "url": cbk_bulletin.LISTING}] if _bulletin_src(4) in used else []
    if any(u.startswith(TBILL_RESULTS) for u in used):
        out.append({"name": TBILL_RESULTS, "url": cbk_auctions.TBILL_LISTING})
    return out


def _pick(inputs: dict[str, dict], *names: str) -> dict[str, dict]:
    return {n: inputs[n] for n in names}


def _yield_parts(figs: Figures, inputs: dict[str, dict], tenor: str) -> dict[str, Any]:
    n = tenor.split("-")[0]
    pair = _pick(inputs, f"rate_{n}", f"prev_rate_{n}")
    bps = figs.add(f"bps_{n}", f"{tenor} yield change", BPS, 1, pair, ["mul", ["sub", f"rate_{n}", f"prev_rate_{n}"], 100])
    now = figs.add(f"yield_{n}", f"{tenor} yield", PLAIN_PCT, 2, _pick(inputs, f"rate_{n}"))
    was = figs.add(f"prev_yield_{n}", f"{tenor} yield, previous week", PLAIN_PCT, 2, _pick(inputs, f"prev_rate_{n}"))
    return {"tenor": tenor, "n": n, "bps": bps, "now": now, "was": was, "change": figs.value(f"bps_{n}")}


def _yield_clause(figs: Figures, parts: dict[str, Any]) -> tuple[float, str]:
    tenor, n, bps, now, was, change = (parts[k] for k in ("tenor", "n", "bps", "now", "was", "change"))
    verb = direction(change, "increased", "decreased", "was unchanged")
    if change == 0:
        figs.hide(f"bps_{n}")
        figs.hide(f"prev_yield_{n}")
        return 0.0, f"the yield on the {tenor} paper {verb} at {now}"
    if now == was:   # a move too small to show at two decimals, as the issues word it
        figs.hide(f"prev_yield_{n}")
        return abs(change), f"the yield on the {tenor} paper {verb} by {bps} to remain relatively unchanged at {now}"
    return abs(change), f"the yield on the {tenor} paper {verb} by {bps} to {now} from {was} recorded the previous week"


def _yields_sentence(figs: Figures, inputs: dict[str, dict]) -> str:
    """The yields as the issues word them: "The yields on the government papers declined, with the yield on the 364-day paper
    decreasing the most by 1.6 bps to 8.99% from 9.01% recorded the previous week, while the yields on the 182-day and 91-day
    papers decreased by 0.9 bps and 0.3 bps to 8.83% and 8.74%, respectively, from 8.84% and 8.74% recorded the previous week."
    That wording needs the three papers to have moved the same way (#46 prints "8.74% from 8.74%" for a 0.3 bps move);
    any other week keeps the paper-by-paper clauses."""
    parts = [_yield_parts(figs, inputs, t) for t in TENORS]
    changes = [x["change"] for x in parts]
    if all(c > 0 for c in changes) or all(c < 0 for c in changes):
        up = changes[0] > 0
        first, *rest = sorted(parts, key=lambda x: -abs(x["change"]))
        r1, r2 = rest
        return (f"The yields on the government papers {'increased' if up else 'declined'}, with the yield on the "
                f"{first['tenor']} paper {'increasing' if up else 'decreasing'} the most by {first['bps']} to {first['now']} "
                f"from {first['was']} recorded the previous week, while the yields on the {r1['tenor']} and {r2['tenor']} "
                f"papers {'increased' if up else 'decreased'} by {r1['bps']} and {r2['bps']} to {r1['now']} and {r2['now']}, "
                f"respectively, from {r1['was']} and {r2['was']} recorded the previous week.")
    clauses = sorted((_yield_clause(figs, x) for x in parts), key=lambda c: -c[0])
    texts = [c[1] for c in clauses]
    return f"On yields, {texts[0]}, {texts[1]}, while {texts[2]}."


def _mm_yields_sentence(figs: Figures, inputs: dict[str, dict]) -> str:
    """The money market paragraph's yields as #45.2026 and #46.2026 word them: the 91-day and 364-day papers only,
    "The yields on the government papers declined, with the yield on the 364-day paper decreasing the most by 1.6 bps to 8.99%
    from 9.01% recorded the previous week, while the yields on the 91-day papers decreased by 0.3 bps to remain relatively
    unchanged from the 8.74% recorded the previous week." Papers that moved in different directions keep their own clauses."""
    parts = [_yield_parts(figs, inputs, t) for t in ("91-day", "364-day")]
    changes = [x["change"] for x in parts]
    if not (all(c > 0 for c in changes) or all(c < 0 for c in changes)):
        c91, c364 = (_yield_clause(figs, x)[1] for x in parts)
        return f"On government papers, {c91}, while {c364}."
    up = changes[0] > 0
    first, second = sorted(parts, key=lambda x: -abs(x["change"]))
    verb = "increased" if up else "decreased"
    tail = (f"by {second['bps']} to remain relatively unchanged from the {second['was']} recorded the previous week"
            if second["now"] == second["was"] else
            f"by {second['bps']} to {second['now']} from {second['was']} recorded the previous week")
    return (f"The yields on the government papers {'increased' if up else 'declined'}, with the yield on the {first['tenor']} "
            f"paper {'increasing' if up else 'decreasing'} the most by {first['bps']} to {first['now']} from {first['was']} "
            f"recorded the previous week, while the yields on the {second['tenor']} papers {verb} {tail}.")


STREAK_LOOKBACK_WEEKS = 60


def oversubscribed_weeks(fetched: Optional[dict[str, Any]], week: Week) -> tuple[Optional[int], str]:
    """How many weeks in a row, ending with ``week``, CBK's T-bill auction was oversubscribed overall (bids over the amount
    offered, the three tenors together), and a note of what was counted.

    Counted back from this week's own auction, one auction for each week by its value date, until a week that was not
    oversubscribed. A week with no readable auction before that, or none found within the lookback, gives (None, why):
    a run that cannot be counted to its start is never stated."""
    auctions = [a for a in (fetched or {}).get("auctions") or []]
    count, w, weeks = 0, week, []
    for _ in range(STREAK_LOOKBACK_WEEKS):
        found = next((a for a in auctions if w.value_date_window[0] <= date.fromisoformat(a["value_date"]) <= w.value_date_window[1]), None)
        if found is None or found.get("error"):
            return None, f"no readable T-bill result for the week ending {w.ending.isoformat()}"
        rows = found.get("rows") or []
        if len(rows) != len(TENORS) or any(r.get("error") or r.get("bids_kes_bn") is None or r.get("offered_kes_bn") is None for r in rows):
            return None, f"the T-bill result of {found['value_date']} could not be read for every tenor"
        bids, offered = sum(r["bids_kes_bn"] for r in rows), sum(r["offered_kes_bn"] for r in rows)
        weeks.append(f"{found['value_date']}: {bids / offered * 100:.1f}%")
        if bids <= offered:
            return count, "; ".join(weeks)
        count += 1
        w = w.previous
    return None, f"the run was still going {STREAK_LOOKBACK_WEEKS} weeks back"


def tbills_block(inputs: Optional[dict[str, dict]], bulletin: Optional[cbk_bulletin.Bulletin],
                 streak: Optional[int] = None, streak_note: Optional[str] = None) -> dict[str, Any]:
    title = "Money Markets, T-Bills Primary Auction"
    if bulletin is None:
        return _missing("tbills", title, NEED_BULLETIN)
    if inputs is None:
        return unavailable_block("tbills", title, _table_reason(
            bulletin, "Table 4", "The bulletin's Table 4 does not print both this week's and the previous week's Treasury "
            "bill auctions."), "The bulletin issued on this week's Friday.")
    figs = Figures()
    ns = [t.split("-")[0] for t in TENORS]
    bids, offered = [f"bids_{n}" for n in ns], [f"offered_{n}" for n in ns]
    pbids, poffered = [f"prev_bids_{n}" for n in ns], [f"prev_offered_{n}" for n in ns]
    sub = figs.add("subscription", "Overall subscription rate", PLAIN_PCT, 1, _pick(inputs, *bids, *offered),
                   ["mul", ["div", ["sum", *bids], ["sum", *offered]], 100])
    psub = figs.add("prev_subscription", "Overall subscription rate, previous week", PLAIN_PCT, 1,
                    _pick(inputs, *pbids, *poffered), ["mul", ["div", ["sum", *pbids], ["sum", *poffered]], 100])
    sub_v, psub_v = figs.value("subscription"), figs.value("prev_subscription")
    moved = direction(sub_v - psub_v, "increasing to", "decreasing to", "coming in at")
    run = f" for the {ordinal_word(streak)} consecutive week" if sub_v > 100 and streak and streak > 1 else ""
    text = [f"This week, T-bills were {'oversubscribed' if sub_v > 100 else 'undersubscribed'}{run}, with the overall "
            f"subscription rate {moved} {sub}, {direction(sub_v - psub_v, 'higher than', 'lower than', 'unchanged from')} "
            f"the subscription rate of {psub} recorded the previous week."]
    tenor_text = {}
    for tenor, n in zip(TENORS, ns):
        s = figs.add(f"subscription_{n}", f"{tenor} subscription rate", PLAIN_PCT, 1, _pick(inputs, f"bids_{n}", f"offered_{n}"),
                     ratio_pct(f"bids_{n}", f"offered_{n}"))
        p = figs.add(f"prev_subscription_{n}", f"{tenor} subscription rate, previous week", PLAIN_PCT, 1,
                     _pick(inputs, f"prev_bids_{n}", f"prev_offered_{n}"), ratio_pct(f"prev_bids_{n}", f"prev_offered_{n}"))
        tenor_text[tenor] = (s, p, figs.value(f"subscription_{n}") - figs.value(f"prev_subscription_{n}"))
    b91 = figs.add("bids_91_bn", "91-day bids received (Kshs bn)", PLAIN, 1, _pick(inputs, "bids_91"), ["div", "bids_91", 1000])
    o91 = figs.add("offered_91_bn", "91-day amount offered (Kshs bn)", PLAIN, 1, _pick(inputs, "offered_91"), ["div", "offered_91", 1000])
    s, p, d = tenor_text["91-day"]
    s2, p2, d2 = tenor_text["182-day"]
    s3, p3, d3 = tenor_text["364-day"]
    # "persisted" only when the 91-day paper drew the highest subscription this week and the week before
    shortest_now = figs.value("subscription_91") >= max(figs.value("subscription_182"), figs.value("subscription_364"))
    shortest_then = (figs.value("prev_subscription_91")
                     >= max(figs.value("prev_subscription_182"), figs.value("prev_subscription_364")))
    lead = ("Investors' preference for the shorter 91-day paper persisted, with the paper receiving"
            if shortest_now and shortest_then else "The 91-day paper received")
    text.append(f"{lead} bids worth Kshs {b91} bn against the offered Kshs {o91} bn, translating to a "
                f"subscription rate of {s}, {direction(d, 'higher than', 'lower than', 'unchanged from')} the subscription "
                f"rate of {p} recorded the previous week.")
    if d2 and d3 and (d2 > 0) == (d3 > 0):
        text.append(f"The subscription rates for the 182-day and 364-day papers {direction(d2, 'increased', 'decreased', 'were unchanged')} "
                    f"to {s2} and {s3}, from {p2} and {p3} recorded the previous week, respectively.")
    else:
        text.append(f"The subscription rate for the 182-day paper {direction(d2, 'increased', 'decreased', 'was unchanged')} to "
                    f"{s2} from {p2} recorded the previous week, while that of the 364-day paper "
                    f"{direction(d3, 'increased', 'decreased', 'was unchanged')} to {s3} from {p3} recorded the previous week.")
    accepted = [f"accepted_{n}" for n in ns]
    acc = figs.add("accepted_bn", "Total accepted (Kshs bn)", PLAIN, 1, _pick(inputs, *accepted), ["div", ["sum", *accepted], 1000])
    tot = figs.add("bids_bn", "Total bids received (Kshs bn)", PLAIN, 1, _pick(inputs, *bids), ["div", ["sum", *bids], 1000])
    rate = figs.add("acceptance", "Acceptance rate", PLAIN_PCT, 1, _pick(inputs, *accepted, *bids),
                    ["mul", ["div", ["sum", *accepted], ["sum", *bids]], 100])
    text.append(f"The government accepted a total of Kshs {acc} bn worth of bids out of Kshs {tot} bn bids received, "
                f"translating to an acceptance rate of {rate}.")
    text.append(_yields_sentence(figs, inputs))
    return computed_block("tbills", title, " ".join(text), figs.items, sources=_tbill_sources(inputs),
                          **({"notes": [streak_note]} if streak_note else {}))


# ---------------------------------------------------------------------------
# 2. T-bonds
# ---------------------------------------------------------------------------

def _bulletin_bond(bulletin: Optional[cbk_bulletin.Bulletin], code: str, key: str) -> Optional[dict[str, Any]]:
    """The bulletin's Table 5 figure for a bond (its last printing), as a second reading in KSh bn."""
    if bulletin is None:
        return None
    codes = bulletin.tbonds.get("codes") or []
    values = bulletin.tbonds.get(key) or []
    if len(values) != len(codes) or code not in codes:
        return None
    index = len(codes) - 1 - codes[::-1].index(code)
    return second_reading(values[index] / 1000, _bulletin_src(5))


# Withholding tax on a bond's interest, as #46.2026 prints it: 10% on the bonds it names (original tenor of ten years or
# more) and 15% on shorter-term bonds. Inferred from that issue and Kenya's rule by tenor; the team has not confirmed it.
WHT_LONG, WHT_SHORT, WHT_LONG_YEARS = 10.0, 15.0, 10.0
WHT_SOURCE = "Withholding tax on bond interest: 10% for bonds of ten years or more, 15% for shorter-term bonds"
INFLATION_RATE_SOURCE_NAME = "Kenya National Bureau of Statistics, Consumer Price Indices and Inflation Rates"


def _original_tenor_years(issue: str) -> Optional[float]:
    """The years in a bond code's last part: FXD1/2019/015 is a 15-year bond, SDB1/2011/030 a 30-year one."""
    m = re.search(r"/(\d{1,3}(?:\.\d)?)$", issue.strip())
    return float(m.group(1)) if m else None


def _inputs_of(figs: Figures, key: str) -> dict[str, Any]:
    return next(f for f in figs.items if f["key"] == key)["inputs"]


def _bond_return_sentences(figs: Figures, rows: list[dict[str, Any]], names: list[str], yields: list[str],
                           cpi: Optional[dict[str, Any]], plural: bool) -> list[str]:
    """"With the inflation rate at 7.3% as of October 2026, the real returns of A and B are 5.3% and 6.3% respectively." and
    the tax equivalent yields sentence, both only from figures that trace: KNBS's rate, CBK's yields, the withholding tax rule."""
    out: list[str] = []
    nm = join_names(names)
    resp = " respectively" if plural else ""
    if cpi is not None:
        month = date.fromisoformat(cpi["month"])
        src = f"{INFLATION_RATE_SOURCE_NAME}, {month:%B %Y}"
        infl = {"inflation": published(cpi["total"]["yy_pct"], src, decimals=1)}
        rate = figs.add("bond_inflation", f"Inflation, {month:%B %Y} (y/y)", PLAIN_PCT, 1, infl)
        real = [figs.add(f"real_return_{i}", f"{n} real return", PLAIN_PCT, 1,
                         {**_inputs_of(figs, f'yield_{i}'), **infl},
                         ["sub", "rate", "inflation"]) for i, n in enumerate(names)]
        out.append(f"With the inflation rate at {rate} as of {month:%B %Y}, the real return{'s' if plural else ''} of {nm} "
                   f"{'are' if plural else 'is'} {join_names(real)}{resp}.")
    tenors = [_original_tenor_years(n) for n in names]
    if all(t is not None and t >= WHT_LONG_YEARS for t in tenors):
        low = figs.add("wht_long", "Withholding tax on the bonds", PLAIN_PCT, 1,
                       {"wht": {**published(None, WHT_SOURCE), "value": WHT_LONG}})
        high = figs.add("wht_short", "Withholding tax on shorter-term bonds", PLAIN_PCT, 1,
                        {"wht": {**published(None, WHT_SOURCE), "value": WHT_SHORT}})
        both = {"wht_long": {**published(None, WHT_SOURCE), "value": WHT_LONG},
                "wht_short": {**published(None, WHT_SOURCE), "value": WHT_SHORT}}
        tax = [figs.add(f"tax_equivalent_{i}", f"{n} tax equivalent yield", PLAIN_PCT, 1,
                        {**_inputs_of(figs, f'yield_{i}'), **both},
                        ["div", ["mul", "rate", ["sub", 100, "wht_long"]], ["sub", 100, "wht_short"]]) for i, n in enumerate(names)]
        pairs = [f"{t} for {n}" for t, n in zip(tax, names)]
        out.append(f"Given the {low} withholding tax on the bonds, the tax equivalent yields for shorter term bonds with "
                   f"{high} withholding tax are {join_names(pairs)}.")
    return out


def last_reopening(history: Optional[dict[str, Any]], bond: str, before: str) -> Optional[dict[str, Any]]:
    """The newest primary auction dated before ``before`` that reopened ``bond`` (CBK prints a remaining life in the tenor cell
    of a reopened bond, and a tenor in years for a new issue), as {value_date, rate, url}, or None."""
    found = None
    for a in (history or {}).get("auctions", []):
        if a.get("kind") != "primary" or a.get("error") or a["value_date"] >= before:
            continue
        for r in a.get("rows", []):
            if r.get("error") or r.get("issue") != bond or r.get("years_to_maturity") is None or r.get("avg_rate_pct") is None:
                continue
            if found is None or a["value_date"] > found["value_date"]:
                found = {"value_date": a["value_date"], "rate": r["avg_rate_pct"], "url": a.get("url")}
    return found


def _notably_sentences(figs: Figures, rows: list[dict[str, Any]], names: list[str], yields: list[str],
                       history: Optional[dict[str, Any]], value_date: str) -> list[str]:
    out = []
    for i, (r, n) in enumerate(zip(rows, names)):
        if r.get("years_to_maturity") is None:
            continue
        prev = last_reopening(history, n, value_date)
        if prev is None:
            continue
        src = f"CBK Treasury bond auction results, value date {prev['value_date']}"
        both = {**_inputs_of(figs, f"yield_{i}"), "last": published(prev["rate"], src, decimals=2)}
        was = figs.add(f"last_reopening_{i}", f"{n} yield at the last reopening ({prev['value_date']})", PLAIN_PCT, 1,
                       {"last": both["last"]})
        now_v, was_v = round_half_up(figs.value(f"yield_{i}"), 1), round_half_up(figs.value(f"last_reopening_{i}"), 1)
        word = "higher than" if now_v > was_v else "lower than" if now_v < was_v else "the same as"
        month = date.fromisoformat(prev["value_date"])
        out.append(f"Notably, the {yields[i]} yield on the {n} was {word} the {was} recorded at the last reopening in "
                   f"{month:%B %Y}.")
    return out


def tbonds_blocks(results: Optional[dict[str, Any]], bulletin: Optional[cbk_bulletin.Bulletin], week: Week,
                  problems: list[str], cpi: Optional[dict[str, Any]] = None, history: Optional[dict[str, Any]] = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(the T-bond blocks, the week's auctioned bonds for the bidding-range context)."""
    title = "T-Bonds Primary Market"
    if results is None:
        why = next((p for p in problems if p.startswith("CBK T-bond results")), "CBK's Treasury bond results could not be fetched.")
        return [unavailable_block("tbonds", title, why, "Draft again once centralbank.go.ke answers.")], []
    auctions = [a for a in results.get("auctions", []) if a.get("kind") == "primary"]
    for a in results.get("auctions", []):   # what this part leaves out is said, never silently dropped
        if a.get("kind") in ("tap", "switch"):
            problems.append(f"T-Bonds Primary Market: the {'tap sale' if a['kind'] == 'tap' else 'switch'} result with value date "
                            f"{a['value_date']} is not printed here (only primary auctions are). Add it by hand if it belongs: {a['url']}")
    for s in results.get("skipped_files", []):
        problems.append(f"T-Bonds Primary Market: the CBK result file {s['file']} was left out because {s['why']}.")
    blocks, bonds = [], []
    for n, auction in enumerate(sorted(auctions, key=lambda a: a["value_date"])):
        block_id = "tbonds" if n == 0 else f"tbonds_{n + 1}"
        rows = [r for r in auction.get("rows", []) if not r.get("error")]
        if auction.get("error") or not rows or auction.get("total_offered_kes_bn") is None:
            blocks.append(unavailable_block(block_id, title, f"CBK's results for the auction with value date "
                                            f"{auction['value_date']} could not be read: {auction.get('error') or 'a figure is missing'}.",
                                            "A readable results PDF on centralbank.go.ke."))
            continue
        src = f"CBK Treasury bond auction results, value date {auction['value_date']}"
        figs = Figures()
        inputs: dict[str, dict] = {"offered": published(auction["total_offered_kes_bn"], src)}
        for i, r in enumerate(rows):
            inputs[f"bids_{i}"] = published(r["bids_kes_bn"], src, second=_bulletin_bond(bulletin, r["issue"], "bids"), decimals=2)
            inputs[f"accepted_{i}"] = published(r["accepted_kes_bn"], src,
                                                second=_bulletin_bond(bulletin, r["issue"], "accepted"), decimals=2)
        bid_names = [f"bids_{i}" for i in range(len(rows))]
        acc_names = [f"accepted_{i}" for i in range(len(rows))]
        sub = figs.add("subscription", "Overall subscription rate", PLAIN_PCT, 1, _pick(inputs, "offered", *bid_names),
                       ["mul", ["div", ["sum", *bid_names], "offered"], 100])
        bids = figs.add("bids_bn", "Bids received (Kshs bn)", PLAIN, 1, _pick(inputs, *bid_names), ["sum", *bid_names])
        offered = figs.add("offered_bn", "Amount offered (Kshs bn)", PLAIN, 1, _pick(inputs, "offered"))
        accepted = figs.add("accepted_bn", "Bids accepted (Kshs bn)", PLAIN, 1, _pick(inputs, *acc_names), ["sum", *acc_names])
        acceptance = figs.add("acceptance", "Acceptance rate", PLAIN_PCT, 1, _pick(inputs, *acc_names, *bid_names),
                              ["mul", ["div", ["sum", *acc_names], ["sum", *bid_names]], 100])
        names, yields, tenors, coupons = [], [], [], []
        for i, r in enumerate(rows):
            names.append(r["issue"])
            yields.append(figs.add(f"yield_{i}", f"{r['issue']} weighted average yield of accepted bids", PLAIN_PCT, 1,
                                   {"rate": published(r["avg_rate_pct"], src,
                                                      second=_bulletin_bond_rate(bulletin, r["issue"]), decimals=2)}))
            tenors.append(figs.add(f"tenor_{i}", f"{r['issue']} years to maturity", PLAIN, 1,
                                   {"years": published(r["years_to_maturity"], src)}) + " years"
                          if r.get("years_to_maturity") is not None else None)
            coupons.append(figs.add(f"coupon_{i}", f"{r['issue']} coupon", PLAIN_PCT, 1,
                                    {"coupon": published(r["coupon_pct"], src)}) if r.get("coupon_pct") is not None else None)
            bonds.append({"issue": r["issue"], "years_to_maturity": r.get("years_to_maturity")})
        plural = len(rows) > 1
        sub_v = figs.value("subscription")
        detail = []
        if all(tenors):
            detail.append(f"{'tenors' if plural else 'a tenor'} to maturity of {join_names(tenors)}{' respectively' if plural else ''}")
        if all(coupons):
            detail.append(f"{'fixed coupon rates' if plural else 'a fixed coupon rate'} of {join_names(coupons)}"
                          f"{' respectively' if plural else ''}")
        # CBK prints a remaining life in the tenor cell of a bond that is being reopened, and a tenor in years for a new issue
        reopened = "re-opened " if all(r.get("years_to_maturity") is not None for r in rows) else ""
        text = (f"During the week, the Central Bank of Kenya released the auction results for the {reopened}treasury bond"
                f"{'s' if plural else ''} {join_names(names)}{' with ' + ' and '.join(detail) if detail else ''}. "
                f"The bond{'s were' if plural else ' was'} "
                f"{'oversubscribed' if sub_v > 100 else 'undersubscribed'}, with the overall subscription rate coming in at "
                f"{sub}, receiving bids worth Kshs {bids} bn against the offered Kshs {offered} bn. The government accepted "
                f"bids worth Kshs {accepted} bn, translating to an acceptance rate of {acceptance}. The weighted average "
                f"yield for the accepted bids for {join_names(names)} came in at {join_names(yields)}"
                f"{' respectively' if plural else ''}.")
        extra = _notably_sentences(figs, rows, names, yields, history, auction["value_date"])
        extra += _bond_return_sentences(figs, rows, names, yields, cpi, plural)
        if extra:
            text += " " + " ".join(extra)
        blocks.append(computed_block(block_id, title, text, figs.items,
                                     sources=[{"name": src, "url": auction.get("url") or results.get("listing_url")}]))
    return blocks, bonds


DRIVERS_TITLE = "Inflation drivers"


def inflation_week(week: Week) -> bool:
    """The inflation part (CPI sentence and the drivers block) is in the weekly issue the week before the monthly report
    (the team, 2026-12-01): the monthly is done in the week that follows the month's end, so this is the issue whose
    following Friday falls in another month (27 Nov 2026: the monthly is done in the week to 4 Dec)."""
    return (week.ending + timedelta(days=7)).month != week.ending.month


def _cycle_end(first: date) -> date:
    """The last day of EPRA's pricing cycle that starts on ``first`` (the 15th to the 14th of the next month)."""
    year, month = (first.year + 1, 1) if first.month == 12 else (first.year, first.month + 1)
    return date(year, month, min(first.day, 28)) - timedelta(days=1)


def fuel_cycle(week: Week) -> tuple[date, bool]:
    """(the first day of the newest EPRA cycle the week's issue can report, whether it was announced in this week).

    EPRA announces on the 14th.  The issue goes out on the Sunday after the week's Friday, so a Saturday's announcement is
    that issue's (#45.2026, for the week ending 13 November, carries the release of Saturday the 14th)."""
    until = week.ending + timedelta(days=1)
    day = until if until.day >= 14 else until.replace(day=1) - timedelta(days=1)
    return day.replace(day=15), day.replace(day=14) >= week.ending - timedelta(days=5)


def fuel_wanted(week: Week) -> bool:
    """Whether the week's issue reports pump prices: EPRA announced them, or it is the week of the inflation part."""
    return fuel_cycle(week)[1] or inflation_week(week)


def bonds_on_sale(fetched: Optional[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every bond of the prospectuses whose period of sale opened in the week."""
    return [b for p in (fetched or {}).get("prospectuses", []) for b in p.get("bonds") or [p]]


def _fuel_input(release: dict[str, Any], product: str) -> dict[str, Any]:
    first, second = release["prices"][product]
    src = f"EPRA press release for the cycle from {ordinal(release['start'])}"
    return scanned(first, f"{src}, table of towns (Nairobi)", second=second_reading(second, f"{src}, breakdown of Nairobi's costs"),
                   decimals=2)


def _fuel_moves(rows: list[tuple[str, float, str, str, str]], noun: str, unit: str, since: str) -> str:
    """"the <noun> for A and B decreased by X and Y <unit> to ..., respectively, from ..., respectively, <since>", the products
    that moved the same way together, as #41, #45 and #50.2026 word it.  Each row: name, move, by how much, now, before."""
    parts = []
    for verb, group in (("decreased", [r for r in rows if r[1] < 0]), ("increased", [r for r in rows if r[1] > 0]),
                        ("remained unchanged", [r for r in rows if r[1] == 0])):
        if not group:
            continue
        group.sort(key=lambda r: -abs(r[1]))
        each = ", respectively," if len(group) > 1 else ""
        by, now, was = (join_names([r[n] for r in group]) for n in (2, 3, 4))
        lead = f"{'those' if parts else f'the {noun}'} for {join_names([r[0] for r in group])} {verb}"
        parts.append((max(abs(r[1]) for r in group), lead + (f" at {now} {unit}{each}" if verb == "remained unchanged" else
                                                             f" by {by} {unit} to {now}{each} from {was}{each} {since}")))
    return ", while ".join(p[1].rstrip(",") for p in parts)


def fuel_block(fetched: Optional[dict[str, Any]], problems: list[str]) -> Optional[dict[str, Any]]:
    """The month's fuel prices in the week EPRA announced them: the Nairobi prices and the landed costs, each with its change.
    What the release does not state (why prices moved, where they go next) stays the analysts' to write."""
    if fetched is None:
        return None
    figs, before = Figures(), fetched["previous"]
    cycle = f"{ordinal(fetched['start'])} to {ordinal(fetched['end'])}"
    names = {"super_petrol": "Super Petrol", "diesel": "Diesel", "kerosene": "Kerosene"}
    rows = []
    for key, name in names.items():
        inputs = {"price": _fuel_input(fetched, key)}
        now = "Kshs " + figs.add(f"fuel_{key}", f"Nairobi {name} price (Kshs per litre)", PLAIN, 1, inputs)
        if before is None:
            rows.append((name, 0.0, "", now, ""))
            continue
        inputs["last"] = _fuel_input(before, key)
        by = "Kshs " + figs.add(f"fuel_{key}_change", f"Nairobi {name} price, change on the previous cycle (Kshs per litre)", PLAIN, 1,
                                inputs, ["sub", "price", "last"])
        was = "Kshs " + figs.add(f"fuel_{key}_last", f"Nairobi {name} price, previous cycle (Kshs per litre)", PLAIN, 1, {"last": inputs["last"]})
        moved = round_half_up(figs.value(f"fuel_{key}_change"), 1)
        if not moved:
            figs.hide(f"fuel_{key}_change")
            figs.hide(f"fuel_{key}_last")
        rows.append((name, float(moved), by, now, was))
    text = ("During the week, the Energy and Petroleum Regulatory Authority (EPRA) released their monthly statement on the maximum "
            f"retail fuel prices in Kenya, effective from {cycle}. Notably, ")
    if before is None:
        problems.append(f"{epra_prices.SOURCE_NAME}: the previous cycle's release could not be read ({fetched['previous_problem']}), "
                        "so the change in prices is left out.")
        text += (f"the maximum allowed prices in Nairobi for {join_names([r[0] for r in rows])} are {join_names([r[3] for r in rows])} "
                 "per litre, respectively.")
    else:
        text += _fuel_moves(rows, "maximum allowed prices in Nairobi", "per litre", f"in {before['start']:%B %Y}") + "."
    if fetched["landed"]:
        src = f"EPRA press release for the cycle from {ordinal(fetched['start'])}, Table 1"
        month = fetched["start"].replace(day=1) - timedelta(days=1)   # Table 1 compares the two months before the cycle
        month_before = month.replace(day=1) - timedelta(days=1)
        costs = []
        for key, name in names.items():
            was_usd, now_usd = fetched["landed"][key]
            pair = {"now": published(now_usd, src), "last": published(was_usd, src)}
            by = figs.add(f"landed_{key}_change", f"{name} landed cost, change over the month", PLAIN_PCT, 1, pair, pct_change("now", "last"))
            now = "USD " + figs.add(f"landed_{key}", f"{name} landed cost (USD per cubic metre)", PLAIN, 1, {"now": pair["now"]})
            was = "USD " + figs.add(f"landed_{key}_last", f"{name} landed cost, month before (USD per cubic metre)", PLAIN, 1, {"last": pair["last"]})
            moved = round_half_up(figs.value(f"landed_{key}_change"), 1)
            if not moved:
                figs.hide(f"landed_{key}_change")
                figs.hide(f"landed_{key}_last")
            costs.append((name, float(moved), by, now, was))
        moves = _fuel_moves(costs, "average landed costs per cubic metre", "", f"in {month_before:%B %Y}").replace("  ", " ").replace(" ,", ",")
        text += f"\n\nIn {month:%B %Y}, {moves}."
    else:
        problems.append(f"{epra_prices.SOURCE_NAME}: the table of landed costs could not be read with certainty, so it is left out.")
    return computed_block("fuel_prices", f"Fuel Prices effective {cycle}", text, figs.items,
                          sources=[{"name": f"EPRA press release, {cycle}", "url": fetched["url"]}])


def _fuel_sentence(form: Any, figs: Figures, fetched: Optional[dict[str, Any]] = None) -> Optional[str]:
    """EPRA's Nairobi pump prices: what the team typed, else what the tool read from EPRA's press releases."""
    start = form.field("fuel_cycle_start")
    products = [(key, name, form.field(f"fuel_{key}"), form.field(f"fuel_{key}_prev")) for key, name in analyst.FUEL_PRODUCTS]
    products = [(k, n, typed(now, WB), typed(last, WB) if last is not None else None) for k, n, now, last in products if now is not None]
    if start is not None and products:
        first = start.day
    elif fetched is not None:
        first, before = fetched["start"], fetched["previous"]
        products = [(k, n, _fuel_input(fetched, k), _fuel_input(before, k) if before else None) for k, n in analyst.FUEL_PRODUCTS]
    else:
        return None
    cycle = f"the cycle from {ordinal(first)} to {ordinal(_cycle_end(first))}"
    clauses, unchanged = [], 0
    for key, name, now, last in products:
        price = figs.add(f"fuel_{key}", f"Nairobi {name} price (Kshs per litre)", PLAIN, 2, {"price": now})
        if last is None:
            clauses.append(f"{name} at Kshs {price}")
            continue
        pair = {"price": now, "last": last}
        was = figs.add(f"fuel_{key}_last", f"Nairobi {name} price, previous cycle (Kshs per litre)", PLAIN, 2, {"last": pair["last"]})
        change = figs.add(f"fuel_{key}_change", f"Nairobi {name} price, change on the previous cycle", PLAIN_PCT, 1, pair,
                          pct_change("price", "last"))
        moved = figs.value(f"fuel_{key}_change")
        if round(moved, 1) == 0:
            figs.hide(f"fuel_{key}_change")
            figs.hide(f"fuel_{key}_last")
            unchanged += 1
            clauses.append(f"{name} at Kshs {price}")
        else:
            clauses.append(f"{name} at Kshs {price} ({direction(moved, 'up', 'down')} {change} from Kshs {was})")
    if unchanged == len(products) and all(p[3] is not None for p in products):
        return (f"EPRA left the maximum retail pump prices in Nairobi unchanged for {cycle}, with {join_names(clauses)} per litre.")
    return f"EPRA's maximum retail pump prices in Nairobi for {cycle} put {join_names(clauses)} per litre."


def _electricity_sentence(form: Any, figs: Figures, week: Week) -> Optional[str]:
    """The monthly pass-through charge on electricity, from what the team typed (a Gazette Notice, reported by the press)."""
    now, last = form.field("electricity_charge"), form.field("electricity_charge_prev")
    if now is None:
        return None
    month = week.ending.strftime("%B %Y")
    charge = figs.add("electricity", "Electricity pass-through charge (Kshs per kWh)", PLAIN, 1, {"charge": typed(now, WB)})
    if last is None:
        return f"The electricity pass-through charge for {month} stood at Kshs {charge} per kWh."
    pair = {"charge": typed(now, WB), "last": typed(last, WB)}
    was = figs.add("electricity_last", "Electricity pass-through charge, previous month (Kshs per kWh)", PLAIN, 1, {"last": pair["last"]})
    change = figs.add("electricity_change", "Electricity pass-through charge, change on the previous month", PLAIN_PCT, 1, pair,
                      pct_change("charge", "last"))
    moved = figs.value("electricity_change")
    if round(moved, 1) == 0:
        figs.hide("electricity_change")
        figs.hide("electricity_last")
        return f"The electricity pass-through charge for {month} was unchanged at Kshs {charge} per kWh."
    return (f"The electricity pass-through charge for {month} {direction(moved, 'rose', 'fell')} {change} to Kshs {charge} per kWh "
            f"(from Kshs {was}).")


def inflation_drivers_block(brent: Optional[dict[str, Any]], form: Any = None, week: Optional[Week] = None,
                            fuel_prices: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
    """The facts under the analysts' inflation projection: what the prices that bear on inflation did.  None when no driver
    could be read or typed.  Brent crude and EPRA's Nairobi pump prices are fetched (a price typed on the form is used
    instead); the electricity pass-through charge is typed on the form.  The projection itself (the range, the drivers it names, what may
    moderate them) stays the analysts' own words."""
    figs, sentences, sources, notes = Figures(), [], [], []
    if brent is not None:
        src = brent["source"]
        inputs = {"close": published(brent["close"], src), "base": published(brent["base_close"], src)}
        price = figs.add("brent", "Brent crude (USD per barrel)", PLAIN, 1, {"close": inputs["close"]})
        base = figs.add("brent_base", "Brent crude at the last month-end (USD per barrel)", PLAIN, 1, {"base": inputs["base"]})
        change = figs.add("brent_change", "Brent crude, change since the last month-end", PLAIN_PCT, 1, inputs, pct_change("close", "base"))
        moved = figs.value("brent_change")
        lead = f"Brent crude closed at USD {price} per barrel on {ordinal(date.fromisoformat(brent['close_date']))}, "
        base_day = ordinal(date.fromisoformat(brent["base_date"]))
        if moved:
            sentences.append(f"{lead}{direction(moved, 'up', 'down')} {change} month to date from USD {base} per barrel on {base_day}.")
        else:
            figs.hide("brent_change")
            sentences.append(f"{lead}unchanged month to date from USD {base} per barrel on {base_day}.")
        sources.append({"name": src})
        notes.append("Yahoo Finance's front-month Brent futures; the issue may read another quote service, so a few "
                     "cents' difference is possible.")
    if form is not None:
        fuel = _fuel_sentence(form, figs, fuel_prices)
        if fuel:
            sentences.append(fuel)
            sources.append({"name": "Energy and Petroleum Regulatory Authority (EPRA), maximum retail pump prices"})
        power = _electricity_sentence(form, figs, week) if week is not None else None
        if power:
            sentences.append(power)
            sources.append({"name": "Energy and Petroleum Regulatory Authority (EPRA), electricity pass-through charges"})
    if not sentences:
        return None
    return computed_block("inflation_drivers", DRIVERS_TITLE, " ".join(sentences), figs.items, sources=sources, notes=notes)


PROSPECTUS_TITLE = "T-Bond prospectus"
_OFFER = {"reopening": "re-opening", "tap": "tap sale", "new issue": "new issue"}


def _several_bonds_text(p: dict[str, Any], src: str, figs: Figures) -> str:
    """An offer of several bonds, worded as #50.2026 prints it (p. 5): "announced the reopening of the 15-year, 20-year and
    30-year fixed coupon Treasury bonds, ..., seeking to raise Kshs 70.0 bn for budgetary support. ..." """
    amount = figs.add("amount_bn", "Amount on offer (Kshs bn)", PLAIN, 1, {"amount": published(p["amount_bn"], src)})
    tenors, terms = [], []
    for i, b in enumerate(p["bonds"], 1):
        code = b["issue"]
        if b["tenor_years"] not in [t for t, _ in tenors]:   # two 30-year bonds are "the 30-year ... bonds"
            tenors.append((b["tenor_years"], figs.add(f"tenor_years_{i}", f"{code} tenor (years)", PLAIN, 0,
                                                      {"tenor": published(b["tenor_years"], src)}) + "-year"))
        coupon = figs.add(f"coupon_{i}", f"{code} coupon rate", PLAIN_PCT, 1, {"coupon": published(b["coupon_pct"], src)})
        years = figs.add(f"years_to_maturity_{i}", f"{code} years to maturity", PLAIN, 1,
                         {"years": published(b["years_to_maturity"], src)})
        terms.append(f"{code} has a {'fixed ' if p.get('fixed_coupon') else ''}coupon rate of {coupon} and a remaining tenor of "
                     f"{years} years to maturity")
    purpose = re.sub(r"^for\s+", "", (p.get("purpose") or "").strip().rstrip("."), flags=re.I)
    offer = {"reopening": "reopening", "tap": "tap sale", "new issue": "issue"}[p["kind"]]
    return (f"During the week, the Central Bank of Kenya announced the {offer} of the {join_names([t for _, t in tenors])} "
            f"{'fixed coupon ' if p.get('fixed_coupon') else ''}Treasury bonds, {join_names([b['issue'] for b in p['bonds']])}, "
            f"seeking to raise Kshs {amount} bn{f' for {purpose[0].lower()}{purpose[1:].lower()}' if purpose else ''}. "
            f"{join_names(terms)}. The period of sale opened on {ordinal(p['sale_start'])} and closes on {ordinal(p['sale_end'])}, "
            f"with the auction and settlement dates set for {ordinal(p['auction_date'])} and {ordinal(p['settlement_date'])}, "
            "respectively.")


def prospectus_blocks(fetched: Optional[dict[str, Any]], problems: list[str]) -> list[dict[str, Any]]:
    """One checked paragraph per prospectus whose period of sale opened this week; none when CBK published none.

    Only the terms CBK prints are written (amount, coupon, years to maturity, dates, withholding tax).  The analysts'
    bid range stays their own call (``bidding_range_block``); no return or tax equivalent yield is worked out here.
    """
    if fetched is None:
        return []
    for u in fetched.get("unread", []):
        if u.get("rank", 0) < 2:   # one of the two newest files: it may be this week's
            problems.append(f"{PROSPECTUS_TITLE}: the CBK prospectus file {u['file']} could not be read ({u['why']}).")
    blocks = []
    for n, p in enumerate(fetched.get("prospectuses", [])):
        src = f"CBK Treasury bond prospectus, {p['issue']}"
        figs = Figures()
        block_id = "tbond_prospectus" if n == 0 else f"tbond_prospectus_{n + 1}"
        if len(p.get("bonds") or []) > 1:
            blocks.append(computed_block(block_id, PROSPECTUS_TITLE, _several_bonds_text(p, src, figs), figs.items,
                                         sources=[{"name": src, "url": p.get("url")}]))
            continue
        years = figs.add("years_to_maturity", "Years to maturity", PLAIN, 1, {"years": published(p["years_to_maturity"], src)})
        coupon = figs.add("coupon", "Coupon rate", PLAIN_PCT, 1, {"coupon": published(p["coupon_pct"], src)})
        amount = figs.add("amount_bn", "Amount on offer (Kshs bn)", PLAIN, 1, {"amount": published(p["amount_bn"], src)})
        tenor = (figs.add("tenor_years", "Tenor (years)", PLAIN, 0, {"tenor": published(p["tenor_years"], src)}) + "-year "
                 if p.get("tenor_years") else "")
        tax = (figs.add("withholding_tax", "Withholding tax", PLAIN_PCT, 1, {"tax": published(p["withholding_tax_pct"], src)})
               if p.get("withholding_tax_pct") is not None else None)
        text = (f"During the week, the Central Bank of Kenya released a prospectus for the {_OFFER[p['kind']]} of {p['issue']}, a "
                f"{tenor}fixed coupon treasury bond with {years} years to maturity. The bond carries a coupon rate of {coupon} and "
                f"Kshs {amount} bn is on offer. The offer runs from {ordinal(p['sale_start'])} to {ordinal(p['sale_end'])}, with the "
                f"auction on {ordinal(p['auction_date'])} and settlement on {ordinal(p['settlement_date'])}.")
        if tax is not None:
            text += f" The bond attracts a withholding tax of {tax}."
        blocks.append(computed_block(block_id, PROSPECTUS_TITLE, text, figs.items, sources=[{"name": src, "url": p.get("url")}]))
    return blocks


def _bulletin_bond_rate(bulletin: Optional[cbk_bulletin.Bulletin], code: str) -> Optional[dict[str, Any]]:
    if bulletin is None:
        return None
    codes = bulletin.tbonds.get("codes") or []
    rates = bulletin.tbonds.get("rates") or []
    if len(rates) != len(codes) or code not in codes:
        return None
    return second_reading(rates[len(codes) - 1 - codes[::-1].index(code)], _bulletin_src(5))


def bidding_range_block(inputs: WeeklyInputs, bonds: list[dict[str, Any]]) -> dict[str, Any]:
    """The analysts' recommended bidding range: their text if they supplied it, else an empty part to fill.

    The NSE curve's yield at the remaining tenor of each bond on sale or auctioned is shown as context only;
    it is never turned into a range.
    """
    title = "T-Bonds: recommended bidding range (the analysts' recommendation)"
    context = []
    curve = inputs.yield_curve
    if curve is not None:
        for b in bonds:
            years = b.get("years_to_maturity")
            at = curve.at(years) if years is not None else None
            if at is not None:
                context.append(f"{b['issue']} ({years:.1f} years): {at:.2f}%")
    note = ""
    if curve is not None:
        note = (f" Context only, from the NSE yield curve of {ordinal(curve.curve_date)}"
                + (f", interpolated at each bond's remaining tenor: {'; '.join(context)}." if context
                   else ": no bond with a known remaining tenor went on sale or was auctioned this week."))
    text = inputs.notes.get("bidding_range")
    if text and not re.search(r"\d\s*%", text):   # a slip saved before the form refused it ("560000") must not be printed
        return unavailable_block(
            "bidding_range", title, f"What was entered (\"{text[:80]}\") has no percentage in it, so it is not printed as a bidding range." + note,
            "Type the analysts' range, with its percentages, under \"This week's inputs\" on the start screen and draft again.")
    if text:
        block = supplied_block("bidding_range", title, text)
        block["context"] = note.strip()
        return block
    return unavailable_block(
        "bidding_range", title,
        "The recommended bidding range is the analysts' own call, not a formula, and none has been entered for this week."
        + note,
        "Type the analysts' range under \"This week's inputs\" on the start screen and draft again.")


def inflation_projection_block(inputs: WeeklyInputs, expected: bool) -> Optional[dict[str, Any]]:
    """The analysts' inflation projection for the month ahead ("remain within 7.2%-7.5%"): their text if they typed it.

    Like the bidding range it is their own call, never a formula and never drafted.  Nothing typed in a week the report
    carries no inflation sentence leaves no block; in an inflation week it is an empty part to fill.
    """
    title = "Inflation projection (the analysts' projection)"
    text = inputs.notes.get("inflation_projection")
    if text:
        return supplied_block("inflation_projection", title, text)
    if not expected:
        return None
    return unavailable_block(
        "inflation_projection", title,
        "The inflation projection is the analysts' own call, not a formula, and none has been entered for this week.",
        "Type the analysts' projection under \"This week's inputs\" on the start screen and draft again.")


# ---------------------------------------------------------------------------
# 3. Money market
# ---------------------------------------------------------------------------

def _top_five(table: dict[str, Any], figs: Figures, key: str, label: str) -> str:
    funds = sorted(table["funds"], key=lambda f: -f["rate"].number)[:5]
    inputs = {f"fund_{i + 1}": typed(f["rate"], WB, scale=100) for i, f in enumerate(funds)}
    return figs.add(key, label, PLAIN_PCT, 2, inputs, ["mean", *inputs])


def money_market_blocks(inputs: WeeklyInputs, tbill_inputs: Optional[dict[str, dict]], week: Week,
                        previous: Optional[WeeklyInputs], warnings: list[str],
                        chart_files: Optional[dict[str, dict[str, bytes]]] = None) -> list[dict[str, Any]]:
    title = "Money Market Performance"
    form = inputs.analyst
    table, placements = form.mmf(), form.field("placements")
    missing = [key for key, found in (("mmf", table), ("placements", placements)) if found is None]
    if missing:
        reason, unblock = form.why(analyst.FI, missing)
        if "mmf" in missing:   # the one input only a person can bring each week: say where it goes, not just that it is absent
            reason += (" The fund table comes from the Daily Nation's Unit Trusts page, which the tool cannot fetch; "
                       "without it there is no Money Market Performance paragraph, fund table or chart this week.")
            unblock = ("In the chat, use the \"Money market fund table from the Daily Nation page\" card: choose the page image, "
                       "read it, check the rows and press Use this table. Or paste the table under \"" + analyst.FORM + "\". "
                       "Then draft again." + (" The 3-month bank placements rate is also needed, typed on the same form."
                                              if "placements" in missing else ""))
        return [unavailable_block("money_market", title, reason, unblock)]
    figs = Figures()
    place = figs.add("placements", "3-month bank placements", PLAIN_PCT, 1, {"placements": typed(placements, WB, scale=100)},
                     flag=PLACEMENTS_FLAG)
    text = [f"In the money markets, 3-month bank placements ended the week at {place} (based on rates offered by various banks)."]
    if tbill_inputs is not None:
        text.append(_mm_yields_sentence(figs, tbill_inputs))
    else:
        warnings.append("Money Market Performance: the T-bill yields are left out (the bulletin's Table 4 was not available).")
    cytonn = next((f for f in table["funds"] if " ".join(str(f["fund"].value).split()).lower().startswith(fi_workbook.CYTONN_FUND)), None)
    if cytonn is None:
        warnings.append("Money Market Performance: the fund table has no Cytonn Money Market Fund row, so its yield is left out.")
    else:
        now = figs.add("cmmf", "Cytonn Money Market Fund yield", PLAIN_PCT, 1, {"cmmf": typed(cytonn["rate"], WB, scale=100)})
        last = form.field("cmmf_last_week")
        if last is None:
            text.append(f"The yield on the Cytonn Money Market Fund closed the week at {now}.")
        else:
            pair = {"cmmf": typed(cytonn["rate"], WB, scale=100), "cmmf_last": typed(last, WB, scale=100)}
            bps = figs.add("cmmf_bps", "Cytonn Money Market Fund yield change", BPS, 1, pair, ["mul", ["sub", "cmmf", "cmmf_last"], 100])
            was = figs.add("cmmf_last", "Cytonn Money Market Fund yield, previous week", PLAIN_PCT, 1, {"cmmf_last": pair["cmmf_last"]})
            change = figs.value("cmmf_bps")
            if round(change, 1) == 0:
                figs.hide("cmmf_bps")
            text.append(f"The yield on the Cytonn Money Market Fund remained unchanged at {now} from {was} recorded the previous week."
                        if round(change, 1) == 0 else
                        f"The yield on the Cytonn Money Market Fund {direction(change, 'increased', 'decreased')} by {bps} to "
                        f"{now} from {was} recorded the previous week.")
    top = _top_five(table, figs, "top5", "Average yield of the Top 5 Money Market Funds")
    prev_table = form.previous_mmf(previous)
    if prev_table is None:
        text.append(f"The average yield on the Top 5 Money Market Funds stood at {top}.")
        warnings.append("Money Market Performance: the Top 5 average is not compared with the previous week, because the "
                        f"previous week's fund table is neither typed nor in a {WB.lower()} among the inputs for the week "
                        f"ending {week.previous_friday.isoformat()}.")
    else:
        was = _top_five(prev_table, figs, "top5_last", "Average yield of the Top 5 Money Market Funds, previous week")
        change = (figs.value("top5") - figs.value("top5_last")) * 100
        five = {f["key"]: f for f in figs.items}
        both = {**{f"now_{k}": v for k, v in five["top5"]["inputs"].items()},
                **{f"last_{k}": v for k, v in five["top5_last"]["inputs"].items()}}
        bps = figs.add("top5_bps", "Top 5 Money Market Funds average yield change", BPS, 1, both,
                       ["mul", ["sub", ["mean", *[k for k in both if k.startswith("now_")]],
                                ["mean", *[k for k in both if k.startswith("last_")]]], 100])
        text.append(f"The average yield on the Top 5 Money Market Funds {direction(change, 'increased', 'decreased', 'was unchanged')} "
                    f"by {bps} to {top} from {was} recorded the previous week.")
    rates = [f["rate"] for f in table["funds"]]
    blocks = [computed_block("money_market", title, " ".join(text), figs.items,
                             sources=_typed_sources(inputs, placements, *rates) + (
                                 _tbill_sources(tbill_inputs) if tbill_inputs else [{"name": _bulletin_src(4), "url": cbk_bulletin.LISTING}]),
                             notes=["The Top 5 average is the average of this week's five highest rates in the fund table."])]
    rows = [{"rank": str(int(f["rank"].number)) if f["rank"].number is not None else str(f["rank"].value),
             "fund": " ".join(str(f["fund"].value).replace("( ", "(").split()), "rate": f["rate"].number * 100}
            for f in table["funds"]]
    block = table_block(
        "mmf_table", table["title"],
        [{"key": "rank", "label": "Rank", "fmt": TEXT}, {"key": "fund", "label": "Fund Manager", "fmt": TEXT},
         {"key": "rate", "label": "Effective Annual Rate", "fmt": PCT, "decimals": 1}],
        rows, "fund", "fund", {"name": inputs.analyst.mmf_source(), "url": None, "as_of": table["published"].isoformat(),
                               # where the rows came from, on the review screen only: the Word source line prints the name
                               "via": table.get("via")})
    block["row_origin"] = ANALYST
    block["origin_note"] = f"Not auto-verified: {table['origin']}. The tool does not read the e-paper, so check the row against the paper."
    if not inputs.analyst.form["fields"].get("mmf_source"):
        block["origin_note"] += (f" The source label was not typed, so the default \"{inputs.analyst.mmf_source()}\" is used; "
                                 "correct it on the form if the table came from the Daily Nation or a fund's website.")
    # A typed rate that differs from the uploaded workbook's is shown to the reviewer on its row.
    block["second_sources"] = [{"row": row["fund"], "column": "rate", "source": typed_source(f["rate"].other, WB),
                                "value": f["rate"].other.number * 100}
                               for row, f in zip(rows, table["funds"]) if getattr(f["rate"], "other", None) is not None]
    if any(a["rate"] < b["rate"] for a, b in zip(rows, rows[1:])):
        warnings.append("The money market fund table is not in descending order of rate as typed; check its ranks.")
    if chart_files is not None:      # the caller draws charts (a draft with the history store); a recheck passes none
        from cytonn_weekly.charts import mmf_block
        chart, files, why = mmf_block.build(figs.items, week.ending)
        if chart is None:
            warnings.append(f"The Money Market Performance chart is not drawn: {why}. Add the team's own chart.")
        else:
            chart_files[mmf_block.MMF_ID] = files
            return blocks + [block, chart]
    return blocks + [block]


# ---------------------------------------------------------------------------
# 4. Liquidity
# ---------------------------------------------------------------------------

def interbank_bps_places(worked: Decimal) -> int:
    """Decimals for the interbank rate change (the investments team, 2026-11-03): one, two when one prints 0.0,
    and 0 when two print 0.00, which the sentence words as unchanged."""
    return next((places for places in (1, 2) if round_half_up(worked, places) != 0), 0)


def liquidity_block(inputs: WeeklyInputs, bulletin: Optional[cbk_bulletin.Bulletin], week: Week,
                    warnings: list[str]) -> dict[str, Any]:
    title = "Liquidity"
    if bulletin is None:
        return _missing("liquidity", title, NEED_BULLETIN)
    this_week = next((w for w in bulletin.interbank_weeks if w["last_day"] == week.thursday), None)
    if this_week is None and week.as_at < week.ending:
        # CBK issues the bulletin early when the Friday is closed, so its last week stops short of the Thursday; the issues print
        # that short week (cytonnreport.com id 859: Kshs 17.8 bn, "Mar 27-Apr 1"; id 839: Kshs 10.1 bn, "Dec 19-23").
        this_week = next((w for w in reversed(bulletin.interbank_weeks) if week.previous_friday <= w["last_day"] < week.thursday), None)
    prev_week = next((w for w in bulletin.interbank_weeks if w["last_day"] == week.previous.thursday), None)
    if this_week is None or prev_week is None:
        return unavailable_block("liquidity", title, _table_reason(
            bulletin, "Table 3", "The bulletin's Table 3 does not print the weekly averages to "
            f"{week.thursday.isoformat()} and {week.previous.thursday.isoformat()}."),
            "The bulletin issued on this week's Friday.")
    src = _bulletin_src(3)
    figs = Figures()
    form = inputs.analyst
    daily = form.interbank()
    if "interbank" in form.errors:
        warnings.append(f"Liquidity: {form.errors['interbank']}")
    driver = form.field("liquidity_driver")   # the team's own words for what drove liquidity; the tool never writes a cause
    cause = f", {driver.value.strip().rstrip('.').strip()}" if driver is not None else ""
    days = {"now": [r for r in daily if week.previous_friday <= r["date"] <= this_week["last_day"]],
            "last": [r for r in daily if week.previous.previous_friday <= r["date"] <= week.previous.thursday]}

    def mean_volume(key: str) -> Optional[dict[str, Any]]:
        rows = [r for r in days.get(key) or [] if r.get("volume") is not None]   # typed rows carry the rate only
        if not rows:
            return None
        return second_reading(sum(r["volume"].number for r in rows) / len(rows),
                              f"analyst input from {WB} {rows[0]['volume'].ref}:{rows[-1]['volume'].a1} (average)", ANALYST)

    vol = {"value": published(this_week["value_mn"], src, second=mean_volume("now"), decimals=0),
           "previous": published(prev_week["value_mn"], src, second=mean_volume("last"), decimals=0)}
    text = []
    if days.get("now") and days.get("last"):
        rate_in = {**{f"now_{i}": typed(r["rate"], WB, scale=100) for i, r in enumerate(days["now"])},
                   **{f"last_{i}": typed(r["rate"], WB, scale=100) for i, r in enumerate(days["last"])}}
        now_names = [k for k in rate_in if k.startswith("now_")]
        last_names = [k for k in rate_in if k.startswith("last_")]
        bps_expr = ["mul", ["sub", ["mean", *now_names], ["mean", *last_names]], 100]
        places = interbank_bps_places(evaluate(bps_expr, rate_in))
        bps = figs.add("rate_bps", "Average interbank rate change", BPS, places or 2, rate_in, bps_expr)
        rate = figs.add("rate", "Average interbank rate", PLAIN_PCT, 1, {k: rate_in[k] for k in now_names}, ["mean", *now_names])
        change = figs.value("rate_bps") if places else 0.0
        if not places:
            figs.hide("rate_bps")
        was_rate = figs.add("rate_last", "Average interbank rate, previous week", PLAIN_PCT, 1,
                            {k: rate_in[k] for k in last_names}, ["mean", *last_names])
        text.append(f"During the week, liquidity in the money markets {direction(change, 'tightened', 'eased', 'was unchanged')} "
                    f"with the average interbank rate {direction(change, 'increasing', 'decreasing', 'unchanged')}"
                    + (f" at {rate}" if not change
                       # as #50.2026 words a move too small to show ("by 0.3 bps to remain relatively unchanged at 8.75%")
                       else f" by {bps} to remain relatively unchanged at {rate}" if rate == was_rate
                       else f" by {bps} to {rate} from {was_rate} recorded the previous week")
                    + f"{cause}.")
        if not change or rate == was_rate:
            figs.hide("rate_last")
    else:
        kesonia = figs.add("kesonia", "KESONIA, weekly average", PLAIN_PCT, 2, {"kesonia": published(this_week["kesonia"], src)})
        text.append(f"During the week, the Kenya Shilling Overnight Interbank Average (KESONIA) averaged {kesonia}{cause}.")
        warnings.append("Liquidity: the change in the average interbank rate is left out; it needs the daily interbank rates, "
                        f"typed under \"{analyst.FORM}\" or in the {WB.lower()} (the bulletin prints KESONIA to two decimals "
                        "only).")
    change = figs.add("volume_change", "Average interbank volumes change", PLAIN_PCT, 1, vol, pct_change("value", "previous"))
    now = figs.add("volume_bn", "Average interbank volumes (Kshs bn)", PLAIN, 1, {"value": vol["value"]}, ["div", "value", 1000])
    was = figs.add("prev_volume_bn", "Average interbank volumes, previous week (Kshs bn)", PLAIN, 1,
                   {"previous": vol["previous"]}, ["div", "previous", 1000])
    moved = figs.value("volume_change")
    text.append(f"The average interbank volumes traded {direction(moved, 'increased', 'decreased', 'were unchanged')} by "
                f"{change} to Kshs {now} bn from Kshs {was} bn recorded the previous week.")
    last_day = this_week["last_day"]
    notes = [f"Friday to {last_day:%A}: {week.previous_friday.isoformat()} to {last_day.isoformat()}."]
    if driver is not None:
        said = (f"Liquidity: the reason given for the week ({driver.value.strip().rstrip('.')}) is {driver.source}. "
                "The tool does not check it.")
        notes.append(said)
        warnings.append(said)
    return computed_block("liquidity", title, " ".join(text), figs.items,
                          sources=[{"name": src, "url": cbk_bulletin.LISTING}]
                          + _typed_sources(inputs, *(r["rate"] for r in daily), *([driver] if driver is not None else [])),
                          notes=notes)


# ---------------------------------------------------------------------------
# 5. Eurobonds
# ---------------------------------------------------------------------------

def _yield_on(series: Optional[fi_workbook.EurobondSeries], bulletin: Optional[cbk_bulletin.Bulletin], day: date,
              maturity: int, history_yields: Optional[dict[tuple[str, date], float]] = None,
              issue_key: Optional[str] = None) -> tuple[Optional[float], Optional[str], Optional[float], Optional[str]]:
    """(yield %, where it was read, the analysts' own figure for the same day, where that was read) for one issue on one day."""
    row = next((r for r in (bulletin.market if bulletin else []) if r["date"] == day), None)
    typed_cell = series.yields.get(day) if series is not None else None
    typed_value = typed_cell.number * 100 if typed_cell is not None else None
    where = typed_source(typed_cell, WB) if typed_cell is not None else None
    if row is not None and maturity in row["eurobond_yields"]:
        return row["eurobond_yields"][maturity], _bulletin_src(6), typed_value, where
    if typed_cell is not None:
        return typed_value, where, None, None
    # Fall back to the history store for base-date yields from previous weeks.
    if history_yields is not None and issue_key is not None:
        stored = history_yields.get((issue_key, day))
        if stored is not None:
            return stored, "history store (a previous week's confirmed data)", None, None
    return None, None, None, None


def _not_verified(where: Optional[str]) -> bool:
    """A yield from the form (typed, or fetched into it) or the workbook: never auto-verified, whoever filled it in."""
    return bool(where) and where.startswith(("analyst input", analyst.FETCHED_SOURCE))


def _typed_yields(wheres: list[Optional[str]]) -> str:
    """How a row's note names the yields it rests on."""
    if wheres and all(w and w.startswith(analyst.FETCHED_SOURCE) for w in wheres):
        return "read by the tool from CBK's earlier bulletins"
    if any(w and "typed on the weekly form" in w for w in wheres):
        return "analyst input typed on the weekly form"
    return f"analyst input from the {WB} 'Eurobond' sheet"


def eurobond_blocks(inputs: WeeklyInputs, bulletin: Optional[cbk_bulletin.Bulletin], week: Week,
                    warnings: list[str], history_db: Optional[Any] = None) -> list[dict[str, Any]]:
    from cytonn_weekly.common.formatting import fmt_value

    title = "Kenya Eurobonds"
    form = inputs.analyst
    series_list = form.eurobonds()
    if "eurobonds" in form.errors:
        warnings.append(f"Kenya Eurobonds: {form.errors['eurobonds']}")
    if bulletin is None and not any(series_list):
        return [unavailable_block("eurobonds", title, "Neither the CBK Weekly Bulletin nor the fixed income workbook for this "
                                  f"week is among this week's inputs, and no Eurobond yields are typed under \"{analyst.FORM}\".",
                                  f"The bulletin or the workbook. {UPLOAD}")]
    issues = [{"key": spec[0], "head": spec[1], "maturity": spec[5], "bond": (int(spec[1][0]), spec[5]), "series": s}
              for spec, s in zip(fi_workbook.EUROBOND_ISSUES, series_list)]
    # The table's days: the last six trading days up to the week's Thursday that any source has.
    known = {r["date"] for r in (bulletin.market if bulletin else [])}
    for it in issues:
        if it["series"] is not None:
            known |= {d for d in it["series"].yields if week.previous.monday <= d <= week.thursday}
    days = sorted(d for d in known if d <= week.thursday)[-6:]
    if len(days) < 2:
        return [unavailable_block("eurobonds", title, _table_reason(
            bulletin, "Table 6", f"No Eurobond yields up to {week.thursday.isoformat()} were found in this week's inputs."),
            f"The bulletin issued on this week's Friday. {UPLOAD}")]
    last, first = days[-1], days[0]
    # The year's and the month's first trading day, as the analysts' series has them.  A series that starts later
    # (typed for a few days only) has neither, and that change row is left out rather than worked out from a later day.
    typed_days = sorted({d for it in issues if it["series"] for d in it["series"].yields})
    year_base = next((d for d in typed_days if d.year == last.year), None)
    if year_base is not None and not (year_base.month == 1 and year_base.day <= 8):
        year_base = None
    month_base = next((d for d in typed_days if (d.year, d.month) == (last.year, last.month)), None)
    if month_base is not None and month_base.day > 7:
        month_base = None

    # Fall back to the history store for base dates the current week's inputs don't cover.
    history_yields: Optional[dict[tuple[str, date], float]] = None
    if history_db is not None and (year_base is None or month_base is None):
        from cytonn_weekly.history import store as history_store
        _hist: dict[tuple[str, date], float] = {}
        _hist_dates: set[date] = set()
        for label, since_d, through_d, is_year in (
            ("year",  date(last.year, 1, 1), date(last.year, 1, 8), True),
            ("month", date(last.year, last.month, 1), date(last.year, last.month, 7), False),
        ):
            if (is_year and year_base is not None) or (not is_year and month_base is not None):
                continue
            try:
                points = history_store.current(history_db, "fi.eurobond.yield", None,
                                               since=since_d.isoformat(), through=through_d.isoformat())
            except Exception:
                points = []
            for p in points:
                _hist[(p["subject"], date.fromisoformat(p["as_of"]))] = float(p["value"])
                _hist_dates.add(date.fromisoformat(p["as_of"]))
        if _hist:
            history_yields = _hist
            if year_base is None:
                candidates = sorted(d for d in _hist_dates if d.year == last.year and d.month == 1 and d.day <= 8)
                if candidates:
                    year_base = candidates[0]
            if month_base is None:
                candidates = sorted(d for d in _hist_dates if d.year == last.year and d.month == last.month and d.day <= 7)
                if candidates:
                    month_base = candidates[0]

    columns = [{"key": "label", "label": "", "fmt": TEXT}] + [
        {"key": it["key"], "label": f"{it['head'][0]} {it['head'][1]}", "fmt": PCT, "decimals": 1} for it in issues]
    rows: list[dict[str, Any]] = []
    seconds: list[dict[str, Any]] = []

    def day_row(day: date) -> dict[str, Any]:
        row: dict[str, Any] = {"label": table_date(day)}
        wheres = []
        from_history = False
        for it in issues:
            value, where, second, second_where = _yield_on(it["series"], bulletin, day, it["maturity"], history_yields=history_yields, issue_key=it["key"])
            row[it["key"]] = value
            if _not_verified(where):
                wheres.append(where)
            if where and "history store" in where:
                from_history = True
            if second is not None:
                seconds.append({"row": row["label"], "column": it["key"],
                                "source": WB if second_where.startswith(f"analyst input from {WB}") else second_where,
                                "value": second})
        if wheres:
            row["_origin"] = ANALYST
            row["_note"] = (f"Not auto-verified: this day's yields are {_typed_yields(wheres)} "
                            "(the bulletin for this week does not print the day). Check them before accepting.")
        elif from_history:
            row["_note"] = "This day's yields are from a previous week's confirmed data in the history store."
        return row

    for base in (year_base, month_base):
        if base is not None and base not in days:
            rows.append(day_row(base))
    rows += [day_row(d) for d in days]

    def change_row(label: str, base: Optional[date]) -> Optional[dict[str, Any]]:
        if base is None:
            return None
        row: dict[str, Any] = {"label": label, "_derived": {}}
        wheres = []
        for it in issues:
            a, where_a, _, _ = _yield_on(it["series"], bulletin, last, it["maturity"], history_yields=history_yields, issue_key=it["key"])
            b, where_b, _, _ = _yield_on(it["series"], bulletin, base, it["maturity"], history_yields=history_yields, issue_key=it["key"])
            if a is None or b is None:
                row[it["key"]] = None
                continue
            how = {"expr": ["sub", "last", "base"], "inputs": {"last": a, "base": b}}
            row[it["key"]] = float(evaluate(how["expr"], how["inputs"]))   # exact, as the checker works it out
            row["_derived"][it["key"]] = how
            wheres += [w for w in (where_a, where_b) if _not_verified(w)]
        if wheres:
            row["_origin"] = ANALYST
            row["_note"] = (f"Not auto-verified: worked out from yields that are {_typed_yields(wheres)}. "
                            "The subtraction is checked; those yields are not.")
        return row

    for label, base in (("Weekly Change", first), ("MTD Change", month_base), ("YTD Change", year_base)):
        row = change_row(label, base)
        if row is None:
            warnings.append(f"Kenya Eurobonds: the {label} row is left out; it needs the yields on the period's first trading "
                            f"day, typed under \"{analyst.FORM}\" or in the {WB.lower()}.")
        else:
            rows.append(row)
    performance = table_block("eurobonds_table", "Cytonn Report: Kenya Eurobonds Performance", columns, rows, "label", "label",
                              {"name": "CBK and National Treasury", "url": cbk_bulletin.LISTING,
                               "as_of": last.isoformat()})
    performance["second_sources"] = seconds
    performance["notes"] = ["Changes are in percentage points."]

    blocks: list[dict[str, Any]] = []
    # The week's biggest mover, from the first and last of the six days.
    moves = []
    for it in issues:
        a, where_a, *sa = _yield_on(it["series"], bulletin, last, it["maturity"], history_yields=history_yields, issue_key=it["key"])
        b, where_b, *sb = _yield_on(it["series"], bulletin, first, it["maturity"], history_yields=history_yields, issue_key=it["key"])
        if a is not None and b is not None:
            moves.append((abs(a - b), it, a, b, where_a, where_b, sa, sb))
    if moves:
        figs = Figures()

        def reading(value, where, second):
            if _not_verified(where):
                return {"value": value, "origin": ANALYST, "source": where}
            if second[0] is None:
                return published(value, where, decimals=3)
            label = WB if second[1].startswith(f"analyst input from {WB}") else second[1]
            return published(value, where, second=second_reading(second[0], label, ANALYST), decimals=3)

        def figures(prefix, move):
            """(name, change, yield now, yield a week earlier) of one issue's move, each recorded as a checked figure."""
            _, it, a, b, where_a, where_b, sa, sb = move
            name = EUROBOND_NAMES[it["key"]]
            pair = {"last": reading(a, where_a, sa), "first": reading(b, where_b, sb)}
            return (name, figs.add(f"{prefix}_bps", f"{name} yield change", BPS, 1, pair, ["mul", ["sub", "last", "first"], 100]),
                    figs.add(f"{prefix}_yield", f"{name} yield", PLAIN_PCT, 1, {"last": pair["last"]}),
                    figs.add(f"{prefix}_previous", f"{name} yield, previous week", PLAIN_PCT, 1, {"first": pair["first"]}))

        ups = sum(1 for m in moves if m[2] > m[3])
        trend = "an upward" if ups == len(moves) else "a downward" if ups == 0 else "a mixed"
        tail = f"The table below shows the summary performance of the Kenyan Eurobonds as of {ordinal(last)}:"
        risers, fallers = [m for m in moves if m[2] > m[3]], [m for m in moves if m[2] < m[3]]
        if risers and fallers:   # mixed: the biggest riser and the biggest faller
            rn, rb, ry, rw = figures("riser", max(risers, key=lambda m: m[0]))
            fn, fb, fy, fw = figures("faller", max(fallers, key=lambda m: m[0]))
            # worded as issue #45.2026 prints it (p. 7): "the 10-year issued in 2018", with no "Eurobond" in the names
            rn, fn = rn.replace(" Eurobond", ""), fn.replace(" Eurobond", "")
            text = (f"During the week, the yields on the Eurobonds registered a mixed performance with the {rn} increased the "
                    f"most by {rb} to {ry} from {rw} recorded the previous week while the yields on the {fn} decreased the most "
                    f"by {fb} to {fy} from {fw} recorded the previous week. {tail}")
        else:
            biggest = max(moves, key=lambda m: m[0])
            name, bps, now, was = figures("biggest", biggest)
            text = (f"During the week, the yields on the Eurobonds were on {trend} trajectory with the yield on the "
                    f"{name}, {direction(biggest[2] - biggest[3], 'increasing', 'decreasing')} the most by {bps} to {now} from "
                    f"{was} recorded the previous week. {tail}")
        blocks.append(computed_block("eurobonds", title, text, figs.items,
                                     sources=[{"name": _bulletin_src(6), "url": cbk_bulletin.LISTING}]
                                     + _typed_sources(inputs, *(c for i in issues if i["series"] for c in i["series"].yields.values()))))

    # The table's fixed rows, per issue: amount issued and years to maturity from the analysts' issue list
    # (the workbook's, or the one typed on the form), else from the bonds' published terms.
    detail_rows = []
    typed_cells = []
    no_yield = []
    stored_terms = False
    for it in issues:
        s = it["series"]
        issue = (s.issue if s is not None else None) or {}
        at_issue = s.yield_at_issue if s is not None else None
        row: dict[str, Any] = {"issue": f"{it['head'][0]} {it['head'][1]}", "amount_bn": None, "years": None, "_origin": ANALYST}
        stored_amount, stored_maturity = ISSUE_TERMS.get(it["bond"], (None, None))
        amount = issue["amount_before"].number if "amount_before" in issue else None
        maturity = issue["maturity"].day if "maturity" in issue else None
        corrected = maturity is not None and maturity == WRONG_MATURITIES.get(it["bond"])
        if corrected:
            warnings.append(f"Kenya Eurobonds: the analysts' issue list still has the {row['issue']} maturing on {maturity:%d/%m/%Y}. "
                            f"The table uses {stored_maturity:%d/%m/%Y}, the bond's published date. Correct the date in the list.")
            maturity = None
        from_terms = [name for name, given, stored in (("amount", amount, stored_amount), ("maturity date", maturity, stored_maturity))
                      if given is None and stored is not None]
        if from_terms:
            stored_terms = True
        # The analysts' own date is the one printed; a year count the published date would change is said, never swapped.
        if maturity is not None and stored_maturity is not None:
            theirs, listed = (fmt_value((d - last).days / 365, NUMBER, 1) for d in (maturity, stored_maturity))
            if theirs != listed:
                warnings.append(f"Kenya Eurobonds: the {row['issue']} matures on {maturity:%d/%m/%Y} in the analysts' issue list and on "
                                f"{stored_maturity:%d/%m/%Y} in {ISSUE_TERMS_SOURCE}. The table prints {theirs} years to maturity "
                                f"from the issue list; the published date gives {listed}. Check which is right.")
        amount = stored_amount if amount is None else amount
        maturity = stored_maturity if maturity is None else maturity
        terms = (f"The {' and the '.join(from_terms)} {'is' if len(from_terms) == 1 else 'are'} from {ISSUE_TERMS_SOURCE}, "
                 + ("as the date in the issue list is a known error." if corrected and len(from_terms) == 1 else
                    "as neither the form nor the workbook gives them correctly." if corrected else
                    "as neither the form nor the workbook gives " + ("it." if len(from_terms) == 1 else "them.")) if from_terms else
                 "The amount and years to maturity are worked out again from the issue list; the typed values are not checked.")
        if at_issue is not None:
            row["yield_at_issue"] = at_issue.number
            row["_note"] = f"Not auto-verified: the yield at issue is an {at_issue.source}. {terms}"
        else:
            row["yield_at_issue"] = YIELDS_AT_ISSUE.get(it["bond"])
            if row["yield_at_issue"] is None:
                no_yield.append(row["issue"])
            row["_note"] = f"Not auto-verified: the yield at issue is from {YIELDS_AT_ISSUE_SOURCE}. {terms}"
        typed_cells += [at_issue] + list(issue.values())
        if amount is not None and maturity is not None:
            row["amount_mn"] = amount
            row["days_to_maturity"] = (maturity - last).days
            row["amount_bn"] = float(evaluate(["div", "amount_mn", 1000], row))
            row["years"] = float(evaluate(["div", "days_to_maturity", 365], row))
        detail_rows.append(row)
    on_form = any(analyst.is_typed(c) for c in typed_cells)
    names = [f"{analyst.FORM}, Eurobond issues"] if on_form else [f"{WB}, 'Eurobond' issue list"] if any(typed_cells) else []
    if stored_terms:
        names.append(ISSUE_TERMS_SOURCE[0].upper() + ISSUE_TERMS_SOURCE[1:])
    details = table_block(
        "eurobonds_issues", "Kenya Eurobonds: amount issued, years to maturity and yield at issue",
        [{"key": "issue", "label": "Issue", "fmt": TEXT},
         {"key": "amount_bn", "label": "Amount Issued (USD bn)", "fmt": NUMBER, "decimals": 1, "expr": ["div", "amount_mn", 1000]},
         {"key": "years", "label": "Years to Maturity", "fmt": NUMBER, "decimals": 1, "expr": ["div", "days_to_maturity", 365]},
         {"key": "yield_at_issue", "label": "Yields at Issue", "fmt": PCT, "decimals": 1}],
        detail_rows, "issue", "issue",
        {"name": "; ".join(names), "url": ISSUE_TERMS_URL if stored_terms else None, "as_of": last.isoformat()})
    details["notes"] = [f"Years to maturity are to {ordinal(last)}, the table's last day.",
                        "The amount is the amount issued, before any buyback."]
    # Reviewed here row by row; the Word export prints these rows inside the performance table, as the issue does.
    details["export"] = False
    blocks.append(details)
    if no_yield:
        blocks.append(unavailable_block(
            "eurobond_yield_at_issue", f"{title}: yield at issue",
            f"No yield at issue is stored or typed for: {', '.join(no_yield)}. It is left blank, never taken from another bond.",
            f"Type it under \"{analyst.FORM}\", Eurobond issues, or add it to YIELDS_AT_ISSUE in fixed_income/weekly.py "
            "from a published Cytonn table."))
    performance["export_grid"] = _eurobond_grid(issues, detail_rows, performance)
    return blocks + [performance]


def _eurobond_grid(issues: list[dict[str, Any]], detail_rows: list[dict[str, Any]], performance: dict[str, Any]) -> list[list[str]]:
    """The table as the issue prints it (issues across, fixed rows on top), built from the checked display strings."""
    from cytonn_weekly.common.formatting import fmt_value

    grid = [[""] + [it["head"][0] for it in issues], ["Tenor"] + [it["head"][1] for it in issues]]
    if detail_rows:
        grid.append(["Amount Issued (USD)"] + [f"{fmt_value(r['amount_bn'], NUMBER, 1)} bn" if r["amount_bn"] is not None else "-"
                                                for r in detail_rows])
        grid.append(["Years to Maturity"] + [fmt_value(r["years"], NUMBER, 1) for r in detail_rows])
        grid.append(["Yields at Issue"] + [fmt_value(r["yield_at_issue"], PCT, 1) for r in detail_rows])
    for row in performance["rows"]:
        grid.append([row["label"]] + [row[it["key"]] for it in issues])
    return grid


# ---------------------------------------------------------------------------
# 6. Shilling
# ---------------------------------------------------------------------------

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
           "December")


def _rate_sources(figures: list[dict[str, Any]], cbk: str) -> list[dict[str, Any]]:
    """The sources the shilling's rates were read from: CBK's daily rates, the bulletin's Table 1, the workbook or the form."""
    used = {i["source"] for f in figures for i in f["inputs"].values()}
    out = [{"name": cbk, "url": cbk_rates.PAGE}] if cbk in used else []
    if _bulletin_src(1) in used:
        out.append({"name": _bulletin_src(1), "url": cbk_bulletin.LISTING})
    if any(u.startswith("analyst input") for u in used):
        out.append({"name": WB})
    if any("typed on the weekly form" in u for u in used):
        out.append({"name": analyst.FORM})
    return out


def shilling_blocks(inputs: WeeklyInputs, bulletin: Optional[cbk_bulletin.Bulletin], rates: Optional[dict[date, float]],
                    week: Week, issue: Optional[previous_issue.Issue], warnings: list[str]) -> list[dict[str, Any]]:
    title = "Kenya Shilling"
    book = inputs.fi_book
    typed_rates = {}
    if book is not None:
        try:
            typed_rates = fi_workbook.read_exchange_rates(book)
        except WorkbookError as exc:
            warnings.append(f"Kenya Shilling: {exc}")
    cbk = "Central Bank of Kenya, Daily KES Exchange Rates"

    def rate(day: date) -> Optional[dict[str, Any]]:
        cell = typed_rates.get(day)
        if rates and day in rates:
            return published(rates[day], cbk, second=typed_second(cell, WB), decimals=2)
        if bulletin is not None and day in bulletin.exchange_rates:
            return published(bulletin.exchange_rates[day], _bulletin_src(1), second=typed_second(cell, WB), decimals=2)
        return typed(cell, WB) if cell is not None else None

    blocks: list[dict[str, Any]] = []
    now, was = rate(week.as_at), rate(week.previous_as_at)
    if now is None or was is None:
        absent = inputs.analyst.unread(analyst.FI) or "the fixed income workbook is not among this week's inputs"
        blocks.append(unavailable_block("shilling", title, f"The US dollar rate for {week.as_at.isoformat()} or "
                                        f"{week.previous_as_at.isoformat()} was not found: CBK's rate table did not answer and "
                                        f"{absent}.",
                                        f"centralbank.go.ke answering, or the {WB.lower()}. {UPLOAD}"))
    else:
        figs = Figures()
        pair = {"friday": now, "last_friday": was}
        bps = figs.add("week_bps", "Shilling's move against the US dollar over the week", BPS, 1, pair,
                       ["mul", pct_change("friday", "last_friday"), 100])
        close = figs.add("rate", f"Shilling per US dollar, {week.as_at:%A}", PLAIN, 1, {"friday": now})
        prev = figs.add("previous_rate", f"Shilling per US dollar, previous {week.previous_as_at:%A}", PLAIN, 1, {"last_friday": was})
        moved = figs.value("week_bps")
        text = [f"During the week, the Kenya Shilling {direction(moved, 'depreciated', 'appreciated', 'was unchanged')} by {bps} "
                f"against the US Dollar, to Kshs {close} from the Kshs {prev} recorded the previous week."]
        # The year's first and last rates are taken from CBK's own table when it answered; the typed sheet
        # is only the fallback (it can hold days CBK published no rate for).
        known = sorted(rates) if rates else sorted(set(typed_rates) | set(bulletin.exchange_rates if bulletin else {}))
        year_days = [d for d in known if d.year == week.as_at.year]
        base = rate(year_days[0]) if year_days else None
        if base is not None and year_days[0].month == 1 and year_days[0].day <= 7:
            ytd = figs.add("ytd_bps", "Shilling's year-to-date move against the US dollar", BPS, 1,
                           {"friday": now, "year_open": base}, ["mul", pct_change("friday", "year_open"), 100],
                           note=f"The year's first rate is {year_days[0].isoformat()}'s.")
            ytd_v = figs.value("ytd_bps")
            sentence = (f"On a year-to-date basis, the shilling has {direction(ytd_v, 'depreciated', 'appreciated', 'been unchanged')} "
                        f"by {ytd} against the dollar")
            last_year = [d for d in known if d.year == week.as_at.year - 1]
            if last_year and last_year[0].month == 1 and last_year[0].day <= 7 and last_year[-1].month == 12:
                ly = figs.add("last_year_bps", f"Shilling's move against the US dollar in {week.as_at.year - 1}", BPS, 1,
                              {"year_close": rate(last_year[-1]), "year_first": rate(last_year[0])},
                              ["mul", pct_change("year_close", "year_first"), 100],
                              note=f"{last_year[0].isoformat()} to {last_year[-1].isoformat()}.")
                ly_v = figs.value("last_year_bps")
                sentence += (f", as compared to the {ly} {direction(ly_v, 'depreciation', 'appreciation', 'change')} recorded in "
                             f"{week.as_at.year - 1}")
            text.append(sentence + ".")
        else:
            warnings.append("Kenya Shilling: the year-to-date move is left out; the year's first rate was not found.")
        blocks.append(computed_block("shilling", title, " ".join(text), figs.items, sources=_rate_sources(figs.items, cbk),
                                     notes=[f"{week.previous_as_at:%A} to {week.as_at:%A}: {week.previous_as_at.isoformat()} to {week.as_at.isoformat()}."]))

    # What supports the shilling: remittances (workbook) and reserves (bulletin).
    figs = Figures()
    support = []
    form = inputs.analyst
    months = form.remittances()
    if "remittances" in form.errors:
        warnings.append(f"Kenya Shilling: {form.errors['remittances']}")
    if months or book is not None:
        if len(months) >= 24:
            latest = months[0]
            this = {f"m{i}": typed(m["total"], WB) for i, m in enumerate(months[:12])}
            prior = {f"p{i}": typed(m["total"], WB) for i, m in enumerate(months[12:24])}
            total = figs.add("remittances_12m", "Diaspora remittances, latest twelve months (USD mn)", PLAIN, 1, this, ["sum", *this])
            before = figs.add("remittances_prior_12m", "Diaspora remittances, same twelve months a year earlier (USD mn)", PLAIN, 1,
                              prior, ["sum", *prior])
            share = figs.add("north_america_share", "North America's share of the latest month's remittances", PLAIN_PCT, 1,
                             {"north_america": typed(latest["north_america"], WB), "month_total": typed(latest["total"], WB)},
                             ratio_pct("north_america", "month_total"))
            diff = figs.value("remittances_12m") - figs.value("remittances_prior_12m")
            month = f"{_MONTHS[latest['month'] - 1]} {latest['year']}"
            pct = figs.add("remittances_change", "Diaspora remittances, change over the twelve months", PLAIN_PCT, 1,
                           {**this, **prior}, ["mul", ["sub", ["div", ["sum", *this], ["sum", *prior]], 1], 100])
            support.append(f"Diaspora remittances {direction(diff, 'increased', 'decreased', 'were unchanged')} by {pct} to a "
                           f"cumulative USD {total} mn in the twelve months to {month}, "
                           f"{direction(diff, 'higher than', 'lower than', 'unchanged from')} the USD {before} mn recorded over the "
                           f"same period in {latest['year'] - 1}. These have continued to cushion the shilling against further "
                           f"depreciation. In the {month} diaspora remittances figures, North America accounted for {share} of "
                           "remittances to Kenya in the period.")
        else:
            warnings.append("Kenya Shilling: the remittances bullet is left out; fewer than 24 months are listed.")
    reserves_text = None
    if bulletin is not None and len(bulletin.reserves) >= 2:
        latest, earlier = bulletin.reserves[-1], bulletin.reserves[-2]
        src = _bulletin_src(2)
        typed_reserves = {}
        if book is not None:
            try:
                typed_reserves = {r["date"]: r for r in fi_workbook.read_reserves(book)}
            except WorkbookError:
                typed_reserves = {}
        cell = next((typed_reserves[d] for d in reversed(week.report_dates) if d in typed_reserves), {}).get("usd_bn")
        usd = {"reserves": published(latest["usd_mn"], src, second=typed_second(cell, WB, 1000), decimals=0),
               "previous": published(earlier["usd_mn"], src)}
        level = figs.add("reserves", "Forex reserves (USD bn)", PLAIN, 1, {"reserves": usd["reserves"]}, ["div", "reserves", 1000])
        cover = figs.add("import_cover", "Months of import cover", PLAIN, 1, {"months": published(latest["months"], src)})
        support.append(f"Improved forex reserves currently at USD {level} bn (equivalent to {cover}-months of import cover), which is "
                       "above the statutory requirement of maintaining at least 4.0-months of import cover and above the EAC "
                       "region's convergence criteria of 4.5-months of import cover")
        change = figs.add("reserves_change", "Forex reserves, change over the week", PLAIN_PCT, 1, usd, pct_change("reserves", "previous"))
        now_level, places = level, 1
        if round_half_up(earlier["usd_mn"] / 1000, 1) == round_half_up(latest["usd_mn"] / 1000, 1):
            # "USD 13.51 bn from USD 13.54 bn", as #50.2026 prints it when one decimal shows no move
            places = 2
            now_level = figs.add("reserves_2dp", "Forex reserves (USD bn, two decimals)", PLAIN, 2, {"reserves": usd["reserves"]},
                                 ["div", "reserves", 1000])
        before = figs.add("previous_reserves", "Forex reserves, previous week (USD bn)", PLAIN, places, {"previous": usd["previous"]},
                          ["div", "previous", 1000])
        moved = figs.value("reserves_change")
        reserves_text = (f"Kenya's forex reserves {direction(moved, 'increased', 'decreased', 'were unchanged')} by {change} during "
                         f"the week to USD {now_level} bn from USD {before} bn recorded the previous week, equivalent to {cover} months "
                         "of import cover, and above the statutory requirement maintaining at least 4.0-months of import cover.")
    if support:
        body = "We expect the shilling to be supported by:\n\n" + "\n".join(f"{n}. {s}" for n, s in zip(("i", "ii", "iii"), support))   # lower-case Roman, as the issue prints it
        if reserves_text:
            body += "\n\n" + reserves_text
        blocks.append(computed_block("shilling_support", "Kenya Shilling: support, and the week's reserves", body, figs.items,
                                     sources=_typed_sources(inputs, *(m["total"] for m in months[:1]))
                                     + [{"name": _bulletin_src(2), "url": cbk_bulletin.LISTING}]))
    else:
        left_out = _table_reason(bulletin, "Table 2", "")
        blocks.append(unavailable_block("shilling_support", "Kenya Shilling: support, and the week's reserves",
                                        "Neither the bulletin's reserves (Table 2) nor the remittances (typed, or in the "
                                        "workbook) are among this week's inputs." + (f" {left_out}" if left_out else ""),
                                        f"The bulletin or the {WB.lower()}. {UPLOAD}"))
    blocks.append(_carried(issue, "shilling_pressure", "Kenya Shilling: what pressures the shilling", shilling_pressure_text,
                           also=(MACRO_SECTION,)))
    return blocks


# ---------------------------------------------------------------------------
# Carried-forward text
# ---------------------------------------------------------------------------

# Where the shilling paragraphs sit when the previous issue is a Markets Review: under "The Kenyan Shilling:" in its
# Kenya Macro Economic Review, not in Fixed Income (checked on issue 892, the Q3'2026 review, 2026-10-13).
MACRO_SECTION = "kenya-macro-economic-review"


def _ends_pressure_bullets(paragraph: str) -> bool:
    """Whether a paragraph after the opening line is no longer one of its bullets."""
    low = paragraph.lower().strip()
    return ("forex reserves" in low[:40] or low.startswith("weekly highlights")
            # a Markets Review follows the bullets with "Key to note, ... Kenya's forex reserves increased by ..."
            or "forex reserves increased" in low or "forex reserves decreased" in low or low.startswith("key to note")
            # ... and then the next subsection's heading ("Monetary Policy:")
            or (low.endswith(":") and len(low.split()) <= 8))


def shilling_pressure_text(paragraphs: list[str]) -> Optional[str]:
    """The previous issue's "expected to remain under pressure" paragraph and its bullets (five lines at most).

    The opening line itself ends in a colon and is always kept; the heading rule applies to the lines after it.
    """
    start = next((n for n, p in enumerate(paragraphs) if p.lower().startswith("the shilling is however expected to remain under pressure")), None)
    if start is None:
        return None
    end = next((n for n in range(start + 1, len(paragraphs)) if _ends_pressure_bullets(paragraphs[n])),
               min(start + 6, len(paragraphs)))
    end = min(end, start + 6)
    lines = paragraphs[start:end]
    return lines[0] + "\n\n" + "\n".join(f"- {line}" for line in lines[1:]) if len(lines) > 1 else lines[0]


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")   # a full stop followed by a capital, so "235.8%" is not an end


_INFLATION_CLAUSE = re.compile(r",?\s+with inflation\b.*?target range of\s*[\d.]+%\s*(?:-|\u2013|to)\s*[\d.]+%", re.I)


def _without_inflation(sentence: str) -> Optional[str]:
    """The sentence without its clause on inflation against CBK's target range (worked out afresh), None if nothing is left."""
    if "target range" not in sentence.lower():
        return sentence
    cut = _INFLATION_CLAUSE.sub("", sentence, count=1)
    return cut if cut != sentence else None   # a clause the pattern does not find: the whole sentence is left out


def outlook_text(paragraphs: list[str], drop_inflation: bool = False) -> Optional[str]:
    """The previous issue's closing rates paragraph, without its own borrowing sentence (worked out afresh here).

    ``drop_inflation``: also without its inflation clause, when this week's inflation sentence is worked out afresh."""
    para = next((p for p in reversed(paragraphs) if p.lower().startswith("rates in the fixed income market")), None)
    if para is None:
        return None
    kept = [s for s in _SENTENCE_END.split(para) if "net domestic borrowing target" not in s.lower()]
    if drop_inflation:
        kept = [t for t in (_without_inflation(s) for s in kept) if t]
    return " ".join(" ".join(kept).split())


def _carried(issue: Optional[previous_issue.Issue], block_id: str, title: str,
             extract: Callable[[list[str]], Optional[str]], slugs: tuple[str, ...] = ("fixed-income",),
             also: tuple[str, ...] = ()) -> dict[str, Any]:
    """Text carried forward from the previous issue's section (the first of ``slugs`` the issue has).

    ``also`` names further sections to try, in order, when the first holds no such paragraph: the first section in
    which ``extract`` finds the text is used.  Text found in one of them says so on the block, and the flag repeats
    it, because it was written for another part of another kind of report.  Without ``also`` nothing changes.
    """
    if issue is None:
        return unavailable_block(block_id, title, "The previous issue could not be read from cytonnreport.com, so there is "
                                 "no text to carry forward. This part is the analysts' own text.",
                                 "Paste the previous issue's address under \"This week's inputs\" and draft again, or write "
                                 "the paragraph by hand.")
    section = issue.section(*slugs)
    text = extract(previous_issue.html_paragraphs(section["body"])) if section else None
    source = {"issue_id": issue.issue_id, "url": issue.url, "published": issue.published.isoformat() if issue.published else None}
    if issue.skipped_twins or issue.kind != "weekly":   # the flag says what kind of issue this is: a twin's stand-in, a review or a Monthly
        source = {**source, "kind": issue.kind}
    if issue.skipped_twins:   # a stripped copy was passed over: the flag names it
        source = {**source, "skipped": list(issue.skipped_twins)}
    if text:
        return carried_block(block_id, title, text, source)
    for slug in also:
        other = issue.sections.get(slug)
        text = extract(previous_issue.html_paragraphs(other["body"])) if other else None
        if text:
            name = other.get("name") or slug
            return carried_block(block_id, title, text, {
                **source, "section": slug,
                "note": f"taken from the {name} of issue {issue.issue_id}, a Markets Review, not from its Fixed Income "
                        "section; check the dates and the period it speaks of"})
    if not also:
        return unavailable_block(block_id, title, f"The previous issue (cytonnreport.com issue {issue.issue_id}) has no "
                                 "paragraph that reads as this part.", "Write the paragraph by hand.")
    wanted = [next((s for s in slugs if s in issue.sections), slugs[0]), *also]
    searched = [s for s in wanted if s in issue.sections]
    absent = [s for s in wanted if s not in issue.sections]
    reason = (f"The previous issue (cytonnreport.com issue {issue.issue_id}) has no paragraph that reads as this part: "
              f"searched {' and '.join(searched) if searched else 'no section'} of issue {issue.issue_id}")
    reason += f"; the issue has no {' or '.join(absent)} section." if absent else "."
    return unavailable_block(block_id, title, reason, "Write the paragraph by hand.")


# ---------------------------------------------------------------------------
# 7a. The Monetary Policy Committee's decision (first of the weekly highlights, in a week it met)
# ---------------------------------------------------------------------------

MPC_TITLE = "Monetary Policy Committee (MPC) Meeting Highlight"
_FIGURE_IN_TEXT = re.compile(r"\b(?!20\d\d\b)(\d+(?:\.(\d+))?)( percent)?")   # a year is not a figure


def _mpc_source(release: dict[str, Any]) -> str:
    return f"CBK MPC press release, meeting of {ordinal(release['meeting'])}"


def mpc_block(fetched: Optional[dict[str, Any]], problems: list[str]) -> Optional[dict[str, Any]]:
    """The week's MPC decision as the issues word it (#32, #40 and #49.2026: "... met on 9th December, 2026, to review the outcome
    of its previous policy decisions and decided to maintain the Central Bank Rate (CBR) at 8.75%, unchanged from the October 2026
    meeting"), then the Committee's own conclusion and its next meeting, as the release states them.  None in a week it did not meet.

    The rate is read against the previous meeting's release as its second reading.  The release's other points (growth, the
    current account, credit and the rest) and any view of the next decision stay the analysts' to write."""
    if fetched is None:
        return None
    release, previous = fetched["release"], fetched["previous"]
    if release is None:
        if not fetched["unread"]:
            return None
        return unavailable_block("mpc", MPC_TITLE, "CBK's press release of this week's MPC meeting could not be read: "
                                 + "; ".join(fetched["unread"]) + ".", "Read the release on CBK's site and write the decision in.")
    src, meeting = _mpc_source(release), release["meeting"]
    second = {"source": _mpc_source(previous), "value": previous["rate"]} if previous else None
    if previous is None:
        problems.append(f"{MPC_TITLE}: the release of the meeting before {ordinal(meeting)} was not found, so the rate was not read "
                        "against it.")
    figs, hold = Figures(), release["decision"] == "hold"
    now = published(release["rate"], src, second=second if hold else None, decimals=2)
    rate = figs.add("cbr", "Central Bank Rate", PLAIN_PCT, 2, {"rate": now})
    since = f"the {previous['meeting']:%B %Y} meeting" if previous else "the previous meeting"
    lead = (f"During the week, the Monetary Policy Committee (MPC) met on {ordinal(meeting)[:-5]}, {meeting.year}, "
            "to review the outcome of its previous policy decisions and decided to ")
    before = release["previous_rate"] if release["previous_rate"] is not None else previous["rate"] if previous else None
    if hold:
        text = f"{lead}maintain the Central Bank Rate (CBR) at {rate}, unchanged from {since}."
    elif before is None:
        text = f"{lead}{'lower' if release['decision'] == 'cut' else 'raise'} the Central Bank Rate (CBR) to {rate}."
    else:
        was = (published(before, src, second=second, decimals=2) if release["previous_rate"] is not None
               else published(before, _mpc_source(previous)))
        bps = figs.add("cbr_change", "Central Bank Rate, change", BPS, 1, {"rate": now, "was": was}, ["mul", ["sub", "rate", "was"], 100])
        old = figs.add("cbr_before", "Central Bank Rate before the meeting", PLAIN_PCT, 2, {"was": was})
        text = (f"{lead}{'lower' if release['decision'] == 'cut' else 'raise'} the Central Bank Rate (CBR) by {bps} to {rate}, "
                f"from {old} at {since}.")
    more = []
    if release["conclusion"]:
        def figure(m: re.Match) -> str:
            return figs.add(f"conclusion_{m.start()}", "Figure in the Committee's conclusion", PLAIN_PCT if m[3] else PLAIN,
                            len(m[2] or ""), {"v": published(float(m[1]), src)})

        more.append(f"The Committee concluded that {_FIGURE_IN_TEXT.sub(figure, release['conclusion'])}.")
    else:
        problems.append(f"{MPC_TITLE}: the Committee's conclusion was not found in the release, so it is left out.")
    if release["next_meeting"]:
        more.append(f"The next MPC meeting is scheduled for {release['next_meeting']}.")
    notes = ["The release's detailed points and Cytonn's own expectation are not drafted; add them from the press release."]
    if release["other_measures"]:
        notes.append("The release also announces another measure (the interest rate corridor, the Discount Window or the Cash Reserve "
                     "Ratio), which is not written here.")
    return computed_block("mpc", f"{meeting:%B %Y} {MPC_TITLE}", "\n\n".join([text, " ".join(more)] if more else [text]), figs.items,
                          sources=[{"name": _mpc_source(r), "url": r["url"]} for r in (release, previous) if r], notes=notes)


# ---------------------------------------------------------------------------
# 7b. Inflation (a sentence of the closing outlook)
# ---------------------------------------------------------------------------

INFLATION_TITLE = "Inflation"
CBK_TARGET_LOW, CBK_TARGET_HIGH = 2.5, 7.5   # CBK's inflation target band (5% with a 2.5 point margin), per cent
CBK_TARGET_SOURCE = "CBK inflation target: 5% with a margin of 2.5 percentage points either way"


def cpi_months(week: Week) -> tuple[date, date]:
    """The month of the latest CPI release and the one before it, as first days.  KNBS prints a month's CPI at its end,
    so for a week ending in a month the latest release is the month before (the sentence names the month it uses)."""
    latest = (week.ending.replace(day=1) - timedelta(days=1)).replace(day=1)
    return latest, (latest - timedelta(days=1)).replace(day=1)


def inflation_inputs(week: Week, fetchers: Fetchers, on_event: Optional[Observer],
                     problems: list[str]) -> Optional[tuple[dict[str, Any], dict[str, Any]]]:
    """KNBS's CPI release of the latest month and of the month before, or None when either cannot be read."""
    out = []
    for month in cpi_months(week):
        got = try_fetch(on_event, f"KNBS CPI release, {month:%B %Y}", fetchers.cpi, month, problems=problems)
        if got is None or not got.get("total") or got["total"].get("yy_pct") is None:
            if got is not None:
                problems.append(f"KNBS CPI release, {month:%B %Y}: the release holds no Total row to read.")
            return None
        out.append(got)
    return out[0], out[1]


def inflation_block(now: dict[str, Any], before: dict[str, Any]) -> dict[str, Any]:
    """"Inflation rose to X% in <month> from Y% in <month>, within the CBK's target range of 2.5%-7.5%."  Every figure is
    KNBS's own year-on-year rate, so the sentence says what the release says and nothing about causes."""
    month, prior = date.fromisoformat(now["month"]), date.fromisoformat(before["month"])
    now_src = f"Kenya National Bureau of Statistics, Consumer Price Indices and Inflation Rates, {month:%B %Y}"
    before_src = f"Kenya National Bureau of Statistics, Consumer Price Indices and Inflation Rates, {prior:%B %Y}"
    band = published(None, CBK_TARGET_SOURCE)
    figs = Figures()
    latest = figs.add("inflation", f"Inflation, {month:%B %Y} (y/y)", PLAIN_PCT, 1,
                      {"yy": published(now["total"]["yy_pct"], now_src, decimals=1)})
    was = figs.add("inflation_before", f"Inflation, {prior:%B %Y} (y/y)", PLAIN_PCT, 1,
                   {"yy": published(before["total"]["yy_pct"], before_src, decimals=1)})
    low = figs.add("target_low", "CBK target range, lower bound", PLAIN_PCT, 1, {"v": {**band, "value": CBK_TARGET_LOW}})
    high = figs.add("target_high", "CBK target range, upper bound", PLAIN_PCT, 1, {"v": {**band, "value": CBK_TARGET_HIGH}})
    rate, prev = figs.value("inflation"), figs.value("inflation_before")
    if rate > prev:
        lead = f"Inflation rose to {latest} in {month:%B %Y} from {was} in {prior:%B %Y}"
    elif rate < prev:
        lead = f"Inflation eased to {latest} in {month:%B %Y} from {was} in {prior:%B %Y}"
    else:
        lead = f"Inflation was unchanged at {latest} in {month:%B %Y}, the same as in {prior:%B %Y}"
    where = "within" if CBK_TARGET_LOW <= rate <= CBK_TARGET_HIGH else "above" if rate > CBK_TARGET_HIGH else "below"
    text = f"{lead}, {where} the CBK's target range of {low}-{high}."
    return computed_block("inflation", INFLATION_TITLE, text, figs.items,
                          sources=[{"name": now_src, "url": now.get("source_url")}],
                          notes=[f"The latest KNBS release read is the one for {month:%B %Y}; if a newer one is out, the "
                                 "sentence is a month behind."])


# ---------------------------------------------------------------------------
# 8. Net domestic borrowing
# ---------------------------------------------------------------------------

BORROWING_TITLE = "Net domestic borrowing against the pro-rated target"


def _borrowing_sentence(figs: Figures, flows: dict[str, dict], net_expr: list, target_cell: Any, fy_start: date, as_at: date,
                        net_flag: str = "", net_note: str = "", net_second: Optional[dict[str, Any]] = None,
                        start_note: str = "") -> str:
    """The closing sentence's three figures, whatever the log came from; worded as the published issues print it ("X% ahead of its prorated ... target", X being net over target)."""
    days = (as_at - fy_start).days
    target = {"target": typed(target_cell, WB)}
    prorated_expr = ["mul", ["div", "target", 364], days]
    net = figs.add("net_borrowing", "Net domestic borrowing (Kshs bn)", PLAIN, 1, flows, net_expr, flag=net_flag, note=net_note)
    if net_second is not None:
        figs.items[-1]["second"] = net_second
    prorated = figs.add("prorated_target", "Pro-rated net domestic borrowing target (Kshs bn)", PLAIN, 1, target, prorated_expr,
                        note=f"{days} days from {fy_start.isoformat()} to the latest auction's "
                             f"value date, {as_at.isoformat()}, over a 364-day year.{start_note}")
    ratio = figs.add("ratio", "Net borrowing as a share of the pro-rated target", PLAIN_PCT, 1, {**flows, **target},
                     ["mul", ["div", net_expr, prorated_expr], 100])
    return (f"The government is {ratio} ahead of its prorated net domestic borrowing target of Kshs {prorated} bn, having a net "
            f"borrowing position of Kshs {net} bn (inclusive of T-bills).")


def _start_note(data: dict[str, Any]) -> str:
    """Said on the pro-rated target when the fiscal year's start is the analysts' own date, not 1 July."""
    if not data.get("fy_start_typed"):
        return ""
    return f" The fiscal year's start, {data['fy_start'].day.isoformat()}, is an {data['fy_start'].source}."


def _cbk_borrowing(inputs: WeeklyInputs, data: dict[str, Any], log: net_borrowing.Log,
                   bulletin: Optional[cbk_bulletin.Bulletin] = None) -> list[dict[str, Any]]:
    """The sentence from CBK's results, and the log it rests on (shown on the review screen, not exported).

    With a bulletin, the advisory check of the log against CBK's outstanding bond stock follows it.
    """
    figs = Figures()
    bills = sum(1 for r in log.rows if r["kind"] == net_borrowing.KINDS[net_borrowing.TBILL])
    note = (f"{log.counted} CBK results from {log.fy_start.isoformat()} to {log.as_at.isoformat()} ({bills} Treasury bill "
            f"auctions, {log.counted - bills} Treasury bond auctions): accepted amounts less redemptions. No switch auction "
            "is counted.")
    this_week = log.typed - log.stored
    if this_week:
        note += (f" Less {this_week} bond redemption{'' if this_week == 1 else 's'} typed under \"{analyst.FORM}\" "
                 f"({net_borrowing.TYPED_LABEL}).")
    if log.stored:
        note += (f" Less {log.stored} bond redemption{'' if log.stored == 1 else 's'} typed in an earlier week of the fiscal "
                 f"year ({net_borrowing.STORED_LABEL}).")
    # A maturity nobody accounted for is its own flagged row in the log, and flags the figure it may overstate.
    text = _borrowing_sentence(figs, log.inputs, log.net_expr, data["target_bn"], log.fy_start, log.as_at,
                               net_flag="; ".join(log.flags + log.unaccounted), net_note=note, start_note=_start_note(data))
    sources = [{"name": net_borrowing.SOURCE_NAME, "url": cbk_auctions.TBILL_LISTING}] + _typed_sources(
        inputs, data["target_bn"], workbook=net_borrowing.WORKBOOK_BORROWING or _target_from_workbook(data["target_bn"]))
    notes = ["Net borrowing is worked out from CBK's Treasury bill and bond auction results: accepted amounts less "
             "redemptions, release by release (the log below). A switch auction is not new debt and is never counted."]
    if log.switches:
        notes.append(net_borrowing.switches_note(log.switches))
    out = [computed_block("borrowing", BORROWING_TITLE, text, figs.items, sources=sources, notes=notes),
           net_borrowing.log_block(log)]
    stock = net_borrowing.stock_check_block(log, bulletin.bond_stock, bulletin.issue_date) if bulletin is not None else None
    return out + ([stock] if stock is not None else [])



def _nse_outstanding(maturity: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The NSE Bond Prices reading for a maturity, or None when NSE's file cannot be fetched or read, or the reading is off.

    Off unless CYTONN_NSE_BOND_OCR=1: it OCRs a full page at two resolutions, which needs memory a small server may not have,
    and the two readings often differ, so the amount is typed as before."""
    if os.environ.get("CYTONN_NSE_BOND_OCR", "").strip() != "1":
        return None
    from cytonn_weekly import paths
    from cytonn_weekly.fixed_income import nse_bond_prices

    try:
        return nse_bond_prices.outstanding_at(date.fromisoformat(maturity["date"]), maturity["bond"], paths.DATA_DIR / "inputs" / "nse_bond_prices")
    except Exception:   # a failed fetch or OCR leaves the question to be asked, as before
        logging.getLogger(__name__).warning("NSE Bond Prices could not be read for %s %s", maturity.get("bond"), maturity.get("date"), exc_info=True)
        return None

def _typed_borrowing(inputs: WeeklyInputs, week: Week, data: dict[str, Any],
                     cbk: Optional[net_borrowing.Log]) -> dict[str, Any]:
    """The sentence from the analysts' own log: typed on the form, else the uploaded workbook's (analyst input)."""
    title = BORROWING_TITLE
    limit = week.value_date_window[1]
    log = [r for r in data["log"] if data["fy_start"].day <= r["date"] <= limit]
    latest = max(r["date"] for r in log) if log else None
    if latest is None or latest < week.value_date_window[0]:
        shown = latest.isoformat() if latest else "none"
        if data["typed_log"]:
            return unavailable_block("borrowing", title, f"The auction log typed under \"{analyst.FORM}\" has no auction settling "
                                     f"in the week after {week.ending.isoformat()} (latest value date: {shown}).",
                                     "Add this week's auction to the typed log and draft again.")
        return unavailable_block("borrowing", title, f"'{fi_workbook.BORROWING_SHEET}' logs no auction settling in the week after "
                                 f"{week.ending.isoformat()} (latest value date: {shown}): workbook not yet updated for this week.",
                                 f"The {WB.lower()} updated for this week. {UPLOAD}")
    figs = Figures()
    flows = {}
    for i, r in enumerate(log):
        flows[f"accepted_{i}"] = typed(r["accepted"], WB)
        flows[f"redemptions_{i}"] = typed(r["redemptions"], WB)
    # CBK's own net, when its results could be read, is the second reading of a log the analysts typed.
    second = None
    if cbk is not None and cbk.usable:
        second = {"value": float(round(cbk.net_bn, 3)), "decimals": 3,
                  "source": f"{net_borrowing.SOURCE_NAME} ({cbk.counted} results to {cbk.as_at.isoformat()})"}
    text = _borrowing_sentence(figs, flows, ["div", ["sum", *flows], 1000], data["target_bn"], data["fy_start"].day, latest,
                               net_second=second, start_note=_start_note(data))
    cells = [data["target_bn"]] + [r["accepted"] for r in log]
    return computed_block("borrowing", title, text, figs.items,
                          sources=_typed_sources(inputs, *cells, workbook=net_borrowing.WORKBOOK_BORROWING))


def borrowing_blocks(inputs: WeeklyInputs, week: Week, fetched: Optional[dict[str, Any]],
                     warnings: list[str], bulletin: Optional[cbk_bulletin.Bulletin] = None,
                     history_db: Optional[Any] = None) -> list[dict[str, Any]]:
    """The net domestic borrowing sentence, and the log it is worked out from.

    The log is CBK's auction results (``fetched``, net_borrowing.fetch_releases).  A log the
    analysts typed on the form overrides it, as analyst input, with CBK's net as its second
    reading.  When CBK's results cannot be fetched or read, the typed log, else the uploaded
    workbook's, is the fallback.  The full-year target is always the analysts' figure.

    A bond redemption CBK prints on no result file is typed on the form ("Other bond redemptions")
    and subtracted on its value date in the log built from CBK's results.  A maturity in CBK's
    "Issues of Treasury Bonds" table that neither a result nor a typed row accounts for is a
    flagged row of the log.  Neither touches a log the analysts typed themselves.
    """
    title = BORROWING_TITLE
    form = inputs.analyst
    data = form.borrowing()
    window = week.value_date_window
    log, cbk_problem = None, "CBK's auction results could not be fetched from centralbank.go.ke."
    if fetched is not None:
        wb = form.wb_borrowing()
        from cytonn_weekly.history import weekly as history_weekly   # imported here: history imports weekly/analyst.py

        other = [{"date": r["date"], "bond": r["bond"], "kes_m": r["amount"].number,
                  "source": typed_source(r["amount"], WB) + (f" (given as: {r['source']})" if r.get("source") else "")}
                 for r in data["redemptions"]]
        # Kept from earlier weeks of this fiscal year; a row typed this week (same day and bond) is the one used.
        typed_here = {(r["date"].isoformat(), history_weekly.bond_subject(r["bond"])) for r in data["redemptions"]}
        stored, store_err = history_weekly.stored_redemptions(data["fy_start"].day, window[1], history_db)
        other += [{"date": s["date"], "bond": s["bond"], "kes_m": s["kes_m"], "stored": True,
                   "source": f"{s['source']}; confirmed by {s['confirmed_by']} on {s['confirmed_on']}"}
                  for s in stored if (s["date"], s["bond"]) not in typed_here]
        log = net_borrowing.build_log(fetched["releases"], data["fy_start"].day, window[1],
                                      workbook_log=wb["log"] if wb else None, cell_source=lambda cell: typed_source(cell, WB),
                                      typed_redemptions=other, maturities=fetched.get("maturities"),
                                      outstanding=_nse_outstanding)
        if store_err:
            log.flags.append(store_err)
        warnings.extend(fetched.get("warnings") or [])
        if log.problems:
            cbk_problem = "; ".join(log.problems) + "."
        elif log.as_at is None or log.as_at < window[0]:
            shown = log.as_at.isoformat() if log.as_at else "none"
            cbk_problem = (f"CBK's results list no auction settling in the week after {week.ending.isoformat()} (latest value "
                           f"date: {shown}).")
            log.problems.append(cbk_problem)
    usable = log is not None and log.usable
    missing = [key for key, found in (("borrowing_target", data["target_bn"]), ("borrowing_log", data["log"] or usable or None))
               if found is None]
    if missing:
        reason, unblock = form.why(analyst.FI, missing)
        if "borrowing_log" in missing:
            reason = f"{reason} {cbk_problem}"
        return [unavailable_block("borrowing", title, reason, unblock)]
    if data["typed_log"]:
        warnings.append(f"Net domestic borrowing: the auction log typed under \"{analyst.FORM}\" is used instead of CBK's "
                        "auction results. It is analyst input; clear it to have the log built from CBK's results.")
        if data["redemptions"]:
            warnings.append(f"Net domestic borrowing: the \"{analyst.TABLES['borrowing_redemptions'].label}\" typed on the form "
                            "are not added to the typed auction log; a redemption belongs in that log as a row.")
        block = _typed_borrowing(inputs, week, data, log)
        return [block] + ([net_borrowing.log_block(log)] if usable and block["kind"] == "computed" else [])
    if usable:
        warnings.extend(log.warnings)
        difference = log.workbook_difference()
        if difference:
            warnings.append(difference)
        return _cbk_borrowing(inputs, data, log, bulletin)
    if data["redemptions"]:
        warnings.append(f"Net domestic borrowing: the \"{analyst.TABLES['borrowing_redemptions'].label}\" typed on the form "
                        f"are not added to the {WB.lower()}'s own log.")
    warnings.append(f"Net domestic borrowing: {cbk_problem} The {WB.lower()}'s own log is used instead, as analyst input.")
    return [_typed_borrowing(inputs, week, data, None)]


# ---------------------------------------------------------------------------
# The section
# ---------------------------------------------------------------------------

def compose_summary(blocks: list[dict[str, Any]], limit: int = 3000) -> str:
    """The section's summary for the CMS: its lead paragraphs, in order, never cut mid-paragraph."""
    lead = [b for b in blocks if b["kind"] in ("computed", "supplied") and b["id"].startswith(("tbills", "tbonds", "bidding_range", "tbond_prospectus", "inflation_projection"))]   # the published summary: T-bills, the bond on offer, then the projection
    decision = next((b["body_md"].split("\n\n")[0] for b in blocks if b["id"] == "mpc" and b["kind"] == "computed"), None)
    first_piece = next((b for b in blocks if b["kind"] == "narrative"), None)
    parts = [b["body_md"] for b in lead if b["id"] != "inflation_projection"]
    if decision:   # the decision's own sentence, after the T-bond paragraphs, as #49.2026 prints it
        parts.append(decision)
    parts += [b["body_md"] for b in lead if b["id"] == "inflation_projection"]
    if first_piece is not None:
        parts.append(first_piece.get("body_md", "").split("\n\n")[0])
    out: list[str] = []
    for p in parts:
        if p and sum(len(x) for x in out) + len(p) <= limit:
            out.append(p)
    return "\n\n".join(out)


def build_fixed_income_review(
    week_ending: Optional[date] = None,
    provider: Optional[NarrativeProvider] = None,
    today: Optional[date] = None,
    inputs: Optional[WeeklyInputs] = None,
    fetchers: Optional[Fetchers] = None,
    on_event: Optional[Observer] = None,
    draft: Optional[Callable[..., dict[str, Any]]] = None,
    inputs_root: Optional[Any] = None,
    tbill_chart: bool = False,
    history_db: Optional[Any] = None,
) -> CoordinatorReview:
    """Fetch what is published, read what was uploaded, work out the section, draft its highlights, check it.

    ``tbill_chart``: add this week's T-bill results to the history store and draw the T-bill yields chart from it (off by
    default, so a caller that has no store of its own, such as a recheck, draws none).  ``history_db``: the store, the default one
    when None.

    A missing input or a source that does not answer never fails the draft: the part that
    needed it is an ``unavailable`` block naming it.  Provider errors propagate, as in every
    section.
    """
    week = week_for(week_ending, today)
    inputs = inputs or WeeklyInputs(week, inputs_root)
    week = week.with_as_at(inputs.week.as_at_set)   # the as-at date the analyst set for the week, if any
    fetchers = fetchers or Fetchers()
    problems: list[str] = []
    warnings: list[str] = [week.holiday_note] if week.holiday_note else []
    notices: list[dict[str, Any]] = []   # the bulletin's refused tables as fields; their sentences are in ``warnings`` too

    bulletin = inputs.bulletin
    bulletin_source: Optional[str] = None      # the address the bulletin was fetched from; None for an uploaded one
    if bulletin is None:
        fetched = try_fetch(on_event, "CBK Weekly Bulletin", fetch_week_bulletin, fetchers.bulletin, week, problems=problems)
        if fetched is not None:
            bulletin_source = fetched[1]
            try:
                store(week, CBK_BULLETIN, fetched[0], fetched[1].rsplit("/", 1)[-1], inputs.root, fetched_from=fetched[1])
                bulletin = cbk_bulletin.parse_bulletin(fetched[0])
            except Exception as exc:  # noqa: BLE001 - an unreadable bulletin is a missing input, not a failed draft
                problems.append(f"CBK Weekly Bulletin: {cbk_bulletin.refused(exc, fetched[0], week.ending)}")
    elif inputs.matches("cbk_bulletin.pdf") is False:
        warnings.append(f"The CBK Weekly Bulletin among this week's inputs is dated {bulletin.issue_date}, not "
                        f"{week.ending.isoformat()}; figures it does not print for this week are left out.")
    if bulletin is not None:   # a table left out is said once here, whatever each part that needed it goes on to say
        warnings.extend(bulletin.unavailable.values())
        notices.extend(bulletin.notices)
    rates = try_fetch(on_event, cbk_rates.SOURCE_NAME, fetchers.usd_rates, problems=problems)
    results = try_fetch(on_event, "CBK T-bond results", fetchers.tbonds, *week.value_date_window, problems=problems)
    issue = try_fetch(on_event, "Previous issue on cytonnreport.com", fetchers.previous_issue, week.ending,
                      inputs.notes.get("previous_issue"), problems=problems)

    wb_tbills = None
    if inputs.fi_book is not None:
        try:
            wb_tbills = fi_workbook.read_tbills(inputs.fi_book, week)
        except WorkbookError as exc:
            warnings.append(f"T-bills cross-check skipped: {exc}")
    rows = _auction_rows(bulletin, week) if bulletin is not None else None
    tbill_results = None
    results_asked = bulletin is not None and rows is None and bool(_missing_tenors(bulletin, week))
    if bulletin is not None and rows is None and _missing_tenors(bulletin, week):
        tbill_results = try_fetch(on_event, TBILL_RESULTS, fetchers.tbill_results, week.previous.value_date_window[0],
                                  week.value_date_window[1], inputs.results_dir, problems=problems)
        rows = _auction_rows(bulletin, week, _results_rows(tbill_results, week))
    tbill_inputs = _tbill_inputs(bulletin, week, wb_tbills, rows) if rows is not None else None
    notice = tbill_notice(bulletin, week, rows, tbill_results)
    if notice is not None:
        notices.append(notice)
    previous_inputs = WeeklyInputs(week.previous, inputs.root)

    chart_blocks: list[dict[str, Any]] = []
    chart_files: dict[str, dict[str, bytes]] = {}
    if tbill_chart:
        from cytonn_weekly.charts.store_block import store_chart_blocks   # imported here: history imports weekly/analyst.py
        from cytonn_weekly.history import interbank as interbank_history
        from cytonn_weekly.history import reserves as reserves_history
        from cytonn_weekly.history import tbills as tbill_history

        found = tbill_results
        if found is None and not results_asked:
            found = try_fetch(on_event, TBILL_RESULTS, fetchers.tbill_results, week.previous.value_date_window[0],
                              week.value_date_window[1], inputs.results_dir, problems=problems)
        if found is not None:
            try:
                tbill_history.top_up(history_db, found["auctions"])
            except Exception as exc:  # noqa: BLE001 - a store that cannot be written leaves the chart stale, never fails the draft
                warnings.append(f"The T-bill history store was not updated with this week's results: {exc}")
        if bulletin is not None and bulletin.reserves:     # this week's Thursday, as the bulletin prints it, for the import cover chart
            try:
                reserves_history.top_up(history_db, [{
                    "issue_date": bulletin.issue_date.isoformat(), "reserves": bulletin.reserves, "error": None,
                    "url": bulletin_source or f"{cbk_bulletin.LISTING} (issue of {bulletin.issue_date.isoformat()}, uploaded)"}])
            except Exception as exc:  # noqa: BLE001 - as above: a store that cannot be written leaves the chart stale, never fails the draft
                warnings.append(f"The reserves history store was not updated with this week's bulletin: {exc}")
        if bulletin is not None and bulletin.interbank:    # this week's days, as the bulletin prints them, for the interbank chart
            try:
                interbank_history.top_up(history_db, [{
                    "issue_date": bulletin.issue_date.isoformat(), "interbank": bulletin.interbank, "basis": bulletin.interbank_basis, "error": None,
                    "url": bulletin_source or f"{cbk_bulletin.LISTING} (issue of {bulletin.issue_date.isoformat()}, uploaded)"}])
            except Exception as exc:  # noqa: BLE001 - as above: a store that cannot be written leaves the chart stale, never fails the draft
                warnings.append(f"The interbank history store was not updated with this week's bulletin: {exc}")
        chart_blocks, chart_files = store_chart_blocks(history_db, week.ending, on_event, closed=bool(week.closed_days))

    streak, streak_note = None, None
    if tbill_inputs is not None:
        bids_now = sum(tbill_inputs[f"bids_{t.split('-')[0]}"]["value"] for t in TENORS)
        offered_now = sum(tbill_inputs[f"offered_{t.split('-')[0]}"]["value"] for t in TENORS)
        if bids_now > offered_now:
            week_start = week.value_date_window[0] - timedelta(weeks=STREAK_LOOKBACK_WEEKS)
            history = try_fetch(on_event, "CBK T-bill auction results, earlier weeks", fetchers.tbill_streak, week_start,
                                week.value_date_window[1], inputs.results_dir, problems=problems)
            streak, how = oversubscribed_weeks(history, week)
            if streak is None:
                warnings.append(f"T-bills: the number of consecutive oversubscribed weeks is left out ({how}).")
            else:
                streak_note = f"Consecutive oversubscribed weeks counted from CBK's results, newest first: {how}."
    blocks: list[dict[str, Any]] = [tbills_block(tbill_inputs, bulletin, streak, streak_note), *chart_blocks]
    inflation_issue = inflation_week(week)
    cpi = inflation_inputs(week, fetchers, on_event, problems) if inflation_issue else None
    latest_cpi = cpi[0] if cpi is not None else None
    if not inflation_issue and results is not None and any(a.get("kind") == "primary" for a in results.get("auctions", [])):
        latest_cpi = try_fetch(on_event, f"KNBS CPI release, {cpi_months(week)[0]:%B %Y}", fetchers.cpi, cpi_months(week)[0],
                               problems=problems)
        if latest_cpi is not None and (latest_cpi.get("total") or {}).get("yy_pct") is None:
            problems.append(f"KNBS CPI release, {cpi_months(week)[0]:%B %Y}: the release holds no Total row to read.")
            latest_cpi = None
    bond_history = None
    if results is not None and any(a.get("kind") == "primary" and any(r.get("years_to_maturity") is not None for r in a.get("rows", []))
                                   for a in results.get("auctions", [])):
        bond_history = try_fetch(on_event, "CBK T-bond auction results, earlier months", fetchers.tbond_history,
                                 week.value_date_window[0] - timedelta(days=TBOND_HISTORY_DAYS), week.value_date_window[0] - timedelta(days=1),
                                 inputs.results_dir, problems=problems)
    bond_blocks, bonds = tbonds_blocks(results, bulletin, week, problems, latest_cpi, bond_history)
    if results is not None and not bond_blocks:
        warnings.append("No Treasury bond auction belongs to this week, so there are no results to report. A week's auction settles "
                        f"in the seven days after its Friday, here {ordinal(week.value_date_window[0])} to "
                        f"{ordinal(week.value_date_window[1])}, and CBK lists none. One that settled earlier belongs to an earlier issue.")
    blocks += bond_blocks
    prospectuses = try_fetch(on_event, "CBK T-bond prospectuses", fetchers.prospectuses, week.monday, week.ending, problems=problems)
    blocks += prospectus_blocks(prospectuses, problems)
    blocks.append(bidding_range_block(inputs, bonds_on_sale(prospectuses) + bonds))
    blocks += money_market_blocks(inputs, tbill_inputs, week, previous_inputs, warnings, chart_files if tbill_chart else None)
    blocks.append(liquidity_block(inputs, bulletin, week, warnings))
    blocks += eurobond_blocks(inputs, bulletin, week, warnings, history_db)
    blocks += shilling_blocks(inputs, bulletin, rates, week, issue, warnings)
    cycle_start, announced = fuel_cycle(week)
    fuel = (try_fetch(on_event, epra_prices.SOURCE_NAME, fetchers.fuel, cycle_start, inputs.results_dir, problems=problems)
            if fuel_wanted(week) else None)
    drivers = inflation_drivers_block(try_fetch(on_event, brent_prices.SOURCE_NAME, fetchers.brent, week.ending, problems=problems),
                                      inputs.analyst, week, fuel) if inflation_issue else None
    if drivers is not None:
        blocks.append(drivers)
    projection = inflation_projection_block(inputs, bool(inflation_issue))
    if projection is not None:
        blocks.append(projection)

    earlier = previous_issue.digest(issue, "fixed-income")
    met = try_fetch(on_event, mpc.SOURCE_NAME, fetchers.mpc, week.ending - timedelta(days=6), week.ending, problems=problems)
    decision = mpc_block(met, problems)
    chart_after = dict(CHART_AFTER)
    if decision is not None:
        blocks.append(decision)
        if tbill_chart and decision["kind"] == "computed":     # the issue prints the rate's chart only in the week of a meeting
            from cytonn_weekly.charts import cbr_chart     # matplotlib loads only when a chart is drawn
            chart, files, why = cbr_chart.build(inputs.fi_book, WB, met["release"], met["previous"], week.ending)
            chart_after["mpc"] = [cbr_chart.CAPTION]
            if chart is None:
                warnings.append(f"The Central Bank Rate chart is not drawn: {why}. Add the team's own chart.")
            else:
                chart_files[cbr_chart.CBR_ID] = files
                blocks.append(chart)
    if decision is not None and decision["kind"] == "computed":   # already written above, so no drafted highlight repeats it
        seen = earlier or {"headings": [], "urls": set()}
        earlier = {"headings": [decision["title"], *seen["headings"]],
                   "urls": seen["urls"] | {previous_issue.norm_url(decision["sources"][0]["url"])}}
    fuel_prices = fuel_block(fuel, problems) if announced else None
    briefs = BRIEFS
    if fuel_prices is not None:   # as for the decision: already written, so no drafted highlight repeats it
        blocks.append(fuel_prices)
        seen = earlier or {"headings": [], "urls": set()}
        earlier = {"headings": [fuel_prices["title"], *seen["headings"]],
                   "urls": seen["urls"] | {previous_issue.norm_url(fuel["url"]), previous_issue.norm_url(fuel["pdf_url"])}}
        briefs = [replace(b, focus=b.focus.replace(", or a fuel price review by EPRA", ""),
                          preferred_domains=tuple(d for d in b.preferred_domains if d != "epra.go.ke")) for b in BRIEFS]
    drafted = (draft or draft_pieces)(briefs, N_HIGHLIGHTS, provider=provider, today=today,
                                      window=(week.ending - timedelta(days=6), week.ending), on_event=on_event,
                                      earlier=earlier)
    blocks += [narrative_block(f"highlight_{p['brief_id']}", p) for p in drafted["pieces"]]
    inflation = inflation_block(*cpi) if cpi is not None else None
    blocks.append(_carried(issue, "outlook", "Rates and outlook (closing paragraph)",
                           lambda paragraphs: outlook_text(paragraphs, drop_inflation=inflation is not None or not inflation_issue)))
    if inflation is not None:
        if blocks[-1]["kind"] == "carried":
            inflation["continues"] = blocks[-1]["id"]   # the export prints the inflation sentence in the outlook's paragraph
        blocks.append(inflation)
    fy_start = inputs.analyst.borrowing()["fy_start"].day
    releases = try_fetch(on_event, net_borrowing.SOURCE_NAME, fetchers.releases, fy_start, week.value_date_window[1],
                         inputs.results_dir, problems=problems)
    closing = borrowing_blocks(inputs, week, releases, warnings, bulletin, history_db)
    if (blocks[-1]["kind"] == "carried" or blocks[-1].get("continues")) and closing[0]["kind"] == "computed":
        closing[0]["continues"] = blocks[-1]["id"]   # the export prints the borrowing sentence in the outlook's paragraph
    blocks += closing

    content = {
        "section": SECTION, "title": TITLE, "week_ending": week.ending.isoformat(),
        "week_start": drafted["week_start"], "week_end": drafted["week_end"],
        "blocks": numbered(blocks), "pieces_found": len(drafted["pieces"]), "pieces_expected": N_HIGHLIGHTS,
        "shortfall": drafted["shortfall"],
        "warnings": list(drafted["warnings"]) + warnings + inputs.hidden_sheet_lines() + inputs.analyst.stale_lines()
                    + inputs.analyst.difference_lines() + problems,
        "notices": notices,
        "chart_notes": [*CHARTS, *chart_after.get("mpc", [])], "chart_reference": CHART_REFERENCE, "chart_after": chart_after,
        "summary": compose_summary(blocks),
    }
    report_blocks(on_event, content)
    review = build_review(content, check_section(content, on_event))
    attach_chart_files(review, chart_files)   # written under the run id once the review is saved
    return review
