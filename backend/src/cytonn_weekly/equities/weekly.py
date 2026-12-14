"""The weekly Equities section, in the real issue's order.

Read from #38.2026 (cytonnreport.com id 891) and the Q3'2026 review's weekly paragraphs
(id 892), 2026-10-09.  The real weekly prints no indices table and no top gainers/losers
table; it is:

1. "Market Performance": the four indices' week (ordered by the size of the move) and year
   to date; the large-cap movers; the Banking Sector index; turnover in USD; foreign
   investors' net position in USD; the market's P/E, dividend yield and PEG.
2. "Universe of Coverage": the 13-company table.
3. "Weekly highlights": cited narrative.
4. The outlook paragraph, carried forward from the previous issue.

Where each figure comes from:

* NASI, NSE 20, NSE 25: KCB IB's weekly report (last Friday and this Friday).
* NSE 10 and the Banking Sector index: the NSE daily price list, read by OCR (it is the only
  public source of either).  An OCR'd level is clean only when a published second source
  confirms it: afx.kwayisi.org's own week and year changes, when afx's page is for that
  Friday.  When only the analysts' typed level agrees with it, it is not auto-verified;
  with nothing to compare, or a disagreement, it is flagged.
* Year opens: the year's first trading day, from that day's NSE price list (OCR), compared
  with the workbook's typed "Year Open" cells.
* Turnover and foreign flows: each day's KES figure divided by that day's CBK rate.  A
  day's equities turnover is KCB's daily "Trading stats > Equities turnover" (not the
  "Equities TO" indicator, which includes ETFs on the weekly report), else the CBK
  bulletin's Table 6, else the NSE price list (OCR).  Foreign net flows by weekday are in
  KCB's weekly report.
* The year-to-date totals, the P/E and dividend yield series, the large-cap list and every
  Universe of Coverage input: typed by the analysts, on the weekly analyst inputs form or in
  the equities workbook (weekly/analyst.py; analyst input, never clean).

Week windows: Monday to Friday throughout.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Callable, Optional

from cytonn_weekly.common.computed import ANALYST, PLAIN, PLAIN_PCT, POINTS, computed_block, evaluate, pct_change
from cytonn_weekly.common.formatting import MULTIPLE, PCT, PRICE, TEXT, round_half_up
from cytonn_weekly.common.http import http_get
from cytonn_weekly.charts.block import chart_blocks
from cytonn_weekly.charts.store import attach as attach_chart_files
from cytonn_weekly.review.blocks import (
    build_review,
    check_section,
    narrative_block,
    numbered,
    table_block,
    unavailable_block,
)
from cytonn_weekly.common.run_events import Observer, report_blocks
from cytonn_weekly.review.model import CoordinatorReview
from cytonn_weekly.equities import companies, etf_prices
from cytonn_weekly.equities import fetcher as afx
from cytonn_weekly.equities.printed import PastIssues
from cytonn_weekly.equities.review_run import BRIEFS
from cytonn_weekly.history import reads as history_reads
from cytonn_weekly.history import weekly as history_weekly
from cytonn_weekly.fixed_income.weekly import _carried
from cytonn_weekly.drafting.base import NarrativeProvider
from cytonn_weekly.drafting.drafter import draft_pieces
from cytonn_weekly.weekly import analyst, cbk_bulletin, cbk_rates, equities_workbook, fi_workbook, kcb, nse_price_list, previous_issue
from cytonn_weekly.weekly import inputs as wi
from cytonn_weekly.weekly.inputs import WeeklyInputs
from cytonn_weekly.weekly.kcb_prices import LARGE_CAPS
from cytonn_weekly.weekly.prose import (
    Fallbacks,
    Figures,
    direction,
    fetch_week_bulletin,
    fallback_notices,
    join_names,
    note_fallback,
    published,
    scanned,
    second_reading,
    try_fetch,
    typed,
    typed_second,
    typed_source,
)
from cytonn_weekly.weekly.week import Week, ordinal, week_for
from cytonn_weekly.weekly.workbook import WorkbookError

SECTION = "equities"
TITLE = "Equities"
N_HIGHLIGHTS = 3
WB = equities_workbook.SOURCE_NAME

SUBSECTIONS = ("Market Performance:", "Universe of Coverage:", "Weekly highlights", "Listed banks and insurers")
CHARTS = ("The charts below indicate the historical P/E and dividend yields of the market (P/E chart)",
          "The charts below indicate the historical P/E and dividend yields of the market (dividend yield chart)")
CHART_REFERENCE = "Cytonn Weekly #38.2026"
CHART_AFTER = {"valuation": list(CHARTS)}   # both charts follow the valuation paragraph in #38.2026

UPLOAD = "Upload it under \"This week's inputs\" on the start screen and draft again."
NEED_WORKBOOK_FOR_CHARTS = ("The equities workbook for this week is not among this week's inputs, and the tool's own history of the market P/E and dividend yield is not long enough yet to draw the chart from.", f"The equities workbook for the week, or the workbook's history imported once into the tool. {UPLOAD}")
NEED_KCB_WEEKLY = ("KCB IB's weekly trading report for this week is not among this week's inputs.",
                   f"KCB IB's weekly report for the Friday. {UPLOAD}")
# With the weekly report slot hidden (inputs.SHOW_KCB_WEEKLY off), the movers need the workbook's 'Gainers & Losers' sheet.
NEED_WORKBOOK_FOR_MOVERS = ("The equities workbook for this week is not among this week's inputs, so the large-cap movers cannot be picked.",
                            f"The equities workbook with its 'Gainers & Losers' sheet updated for the week. {UPLOAD}")


def need_movers_source() -> tuple[str, str]:
    return NEED_KCB_WEEKLY if wi.SHOW_KCB_WEEKLY else NEED_WORKBOOK_FOR_MOVERS


def foreign_missing(days: str) -> tuple[str, str]:
    """(why, what to do) when a weekday has no foreign net flow; names the weekly report only while its slot is shown."""
    if wi.SHOW_KCB_WEEKLY:
        return (f"No foreign net flow was found for {days}: KCB IB's weekly report (which lists each weekday) is not among "
                "this week's inputs, and neither is that day's daily report.",
                f"KCB IB's weekly report, or the daily report for each missing day. {UPLOAD}")
    return (f"No foreign net flow was found for {days}: that day's KCB IB daily report is not among this week's inputs.",
            f"The KCB IB daily report for each missing day. {UPLOAD}")

INDEX_NAMES = {"nse_10": "NSE 10", "nse_25": "NSE 25", "nse_20": "NSE 20", "nasi": "NASI"}
FOOTNOTES = ("*Target Price as per Cytonn Analyst estimates", "**Upside/ (Downside) is adjusted for Dividend Yield",
             "***Dividend Yield is calculated using FY’2025 Dividends")

# The workbook's large-cap names and the tickers KCB's report lists them under.
LARGE_CAP_TICKERS = {"safaricom": "SCOM", "equity group": "EQTY", "kcb": "KCB", "co-operative": "COOP", "absa bank": "ABSA",
                     "standard chartered": "SCBK", "i&m holdings": "IMH", "stanbic": "SBIC", "dtbk": "DTK", "ncba": "NCBA",
                     "hfcb group": "HFCK"}
# 'Gainers & Losers' tickers as the paragraphs print them (the October 2026 Monthly and the Q3'2026 review), and the
# two that KCB IB's report lists under another ticker.
# Ryan's names (5 Nov 2026) for Co-op, BAT and DTBK; the tables keep their short names.  Bamburi's was not given.
SHEET_NAMES = {"SCOM": "Safaricom", "EQTY": "Equity", "COOP": "Co-operative Bank", "BAMB": "Bamburi Cement",
               "SCBK": "Standard Chartered Bank", "STANBIC": "Stanbic", "BAT": "British American Tobacco",
               "DTBK": "Diamond Trust Bank of Kenya"}
BAMBURI_FLAG = "the name \"Bamburi Cement\" is assumed: the team did not give the name to print for Bamburi, check it"
KCB_TICKERS = {"DTBK": "DTK", "STANBIC": "SBIC"}
# Ryan confirmed on 5 Nov 2026 that the banking paragraph names banks only.  He did not itemise which of the twelve are
# banks, so if this list changes the reviewer is still asked to check it.
BANKS = ("EQTY", "KCB", "COOP", "ABSA", "SCBK", "DTBK", "NCBA", "STANBIC")
# BANKS under the tickers KCB IB's report uses, for the typed-list path.
BANK_KEYS = {*BANKS, *(KCB_TICKERS[b] for b in BANKS if b in KCB_TICKERS)}
LARGE_CAP_FLAG = ("check the names: this sentence names the biggest movers among the team's large-cap list, which is the "
                  "equities team's stated rule, but the published issues have not always followed it (they have named EABL, "
                  "which is not on the list, and passed over bigger movers)")
PE_FLAG = ("typed from Bloomberg's NASI P/E. The Bloomberg login exists, but whether the licence allows scripted retrieval "
           "is not settled, so the tool does not read it and the P/E stays a typed number")

def _peg_reading(peg: float) -> str:
    """", an indication that the market is slightly undervalued relative to its future growth", as #45.2026 and #46.2026 word a
    0.9x PEG. "Slightly" is used within 0.1 of 1.0x, which is how far those two issues go; a PEG that shows as 1.0x says nothing."""
    shown = float(round_half_up(peg, 1))
    if shown == 1.0:
        return ""
    near = "slightly " if abs(shown - 1.0) <= 0.1 else ""
    return f", an indication that the market is {near}{'undervalued' if shown < 1.0 else 'overvalued'} relative to its future growth"


PEG_TEXT = ("A PEG ratio greater than 1.0x indicates the market may be overvalued while a PEG ratio less than 1.0x indicates "
            "that the market is undervalued.")


@dataclass
class Fetchers:
    """Every network call the section makes, so tests can replace each one."""

    usd_rates: Callable[[], dict[date, float]] = cbk_rates.fetch_usd_rates
    price_list: Callable[[date], bytes] = nse_price_list.fetch_price_list
    read_box: Callable[..., nse_price_list.IndexBox] = nse_price_list.read_index_box_cached
    afx_page: Callable[[], bytes] = lambda: http_get(afx.BASE)
    bulletin: Callable[[date], tuple[bytes, str]] = cbk_bulletin.fetch_bulletin
    previous_issue: Callable[[date, Optional[str]], previous_issue.Issue] = (
        lambda day, ref: previous_issue.find_previous_issue(day, reference=ref))
    etf_prices: Callable[[], dict[date, dict[str, float]]] = etf_prices.fetch_prices


OCR_NAMES = {"nse_10": "NSE 10 Share Index", "nse_20": "NSE 20 Share Index", "nse_25": "NSE 25 Share Index",
             "nasi": "NSE All Share Index", "banking": "Banking Sector Share Index"}


def _price_list_url(day: date) -> str:
    return f"{nse_price_list.BASE}/{day.strftime('%d-%b-%y').upper()}.pdf"


def _ocr_check(day: date, what: str) -> str:
    """What to compare a single OCR reading with: the price list itself, by its address, or the equities team's figure."""
    return (f"Open the NSE daily price list of {day.isoformat()} ({_price_list_url(day)}) and "
            f"read {what}, or check it against the equities team's own figure for that day, before accepting")


def _typed_sources(inputs: WeeklyInputs, *cells: Any) -> list[dict[str, Any]]:
    """The analysts' sources a part rests on: the workbook when one is uploaded, the form when a value was typed."""
    names = [WB] if inputs.equities_book is not None else []
    if any(analyst.is_typed(c) for c in cells):
        names.append(analyst.FORM)
    return [{"name": n} for n in names]


# ---------------------------------------------------------------------------
# Sources gathered once
# ---------------------------------------------------------------------------

@dataclass
class Mover:
    """One large cap's week: its change, the inputs and expression it is worked out from, and KCB's reading if any."""

    ticker: str
    name: str
    change: Any
    inputs: dict[str, dict[str, Any]]
    expr: Optional[list] = None
    second: Optional[dict[str, Any]] = None


@dataclass
class Market:
    week: Week
    inputs: WeeklyInputs
    bulletin: Optional[cbk_bulletin.Bulletin]
    rates: dict[date, dict[str, Any]]                # day -> an input (the CBK rate, with where it was read)
    boxes: dict[date, nse_price_list.IndexBox]       # OCR'd price lists, by day
    year_open_day: Optional[date]
    afx: Optional[dict[str, dict[str, float]]]       # afx's own week and year changes, only when its page is for the Friday
    typed_indices: Optional[dict[str, dict[str, Any]]]
    fallbacks: Fallbacks = field(default_factory=dict)   # CBK figures that came from another source, for the notices
    past: Optional[PastIssues] = None                # what the last published issues print, read only when a figure needs them


TABLE_6_NAMES = {"nasi": "NASI close", "nse_20": "NSE 20 close", "nse_25": "NSE 25 close"}


def _table_6(m: Market, day: Optional[date], key: str) -> tuple[Optional[float], str]:
    """(the bulletin's Table 6 figure for the day, or None, and why there is none, as a sentence for the analyst)."""
    if m.bulletin is None:
        return None, "The CBK Weekly Bulletin for this week was not available."
    if "Table 6" in m.bulletin.unavailable:
        return None, "CBK Table 6 could not be read."
    row = next((r for r in m.bulletin.market if r["date"] == day), None)
    if row is None:
        return None, "CBK Table 6 does not cover that day."
    if row.get(key) is None:
        return None, "CBK Table 6 has no figure for that day."
    return row[key], ""


def _box(fetchers: Fetchers, inputs: WeeklyInputs, day: date, on_event: Optional[Observer], problems: list[str]
         ) -> Optional[nse_price_list.IndexBox]:
    def read() -> nse_price_list.IndexBox:
        return fetchers.read_box(fetchers.price_list(day), inputs.cache_dir)

    box = try_fetch(on_event, f"NSE daily price list, {day.isoformat()} (OCR)", read, problems=problems)
    if box is not None and box.list_date is not None and box.list_date != day:
        problems.append(f"NSE daily price list for {day.isoformat()}: the list itself is dated {box.list_date.isoformat()}; not used")
        return None
    return box


def _year_open(fetchers: Fetchers, inputs: WeeklyInputs, year: int, on_event: Optional[Observer], problems: list[str]
               ) -> tuple[Optional[date], Optional[nse_price_list.IndexBox]]:
    """The year's first trading day and its price list: the first of 2 to 8 January that NSE has a list for."""
    for n in range(2, 9):
        day = date(year, 1, n)
        if day.weekday() >= 5:
            continue
        try:
            pdf = fetchers.price_list(day)
        except LookupError:
            continue
        except Exception as exc:  # noqa: BLE001 - NSE not answering is a named problem, not a failed draft
            problems.append(f"NSE daily price list, {day.isoformat()}: {type(exc).__name__}: {exc}"[:300])
            return None, None
        box = try_fetch(on_event, f"NSE daily price list, {day.isoformat()} (OCR, the year's first trading day)",
                        lambda: fetchers.read_box(pdf, inputs.cache_dir), problems=problems)
        return (day, box) if box is not None else (None, None)
    return None, None


def _afx_changes(fetchers: Fetchers, week: Week, today: date, on_event: Optional[Observer]) -> Optional[dict[str, dict[str, float]]]:
    """afx's one-week and year-to-date changes, only while its page is still the Friday's close."""
    if not week.as_at <= today <= week.ending + timedelta(days=2):
        return None   # afx shows the latest close only; by Monday's close it is no longer this week's
    page = try_fetch(on_event, afx.SOURCE_NAME, fetchers.afx_page)
    if page is None:
        return None
    html = page.decode("utf-8", errors="replace")
    as_of = afx.parse_as_of(html)
    if not as_of or as_of[:10] != week.as_at.isoformat():
        return None
    keys = {"NASI": "nasi", "NSE25": "nse_25", "NSE20": "nse_20", "NSE10": "nse_10", "BANKING": "banking"}
    out = {}
    for row in afx.parse_indices(html):
        key = keys.get(str(row["index"]).upper().replace(" ", "").replace("_", ""))
        if key and row.get("wow_pct") is not None:
            out[key] = {"wow": row["wow_pct"], "ytd": row.get("ytd_pct")}
    return out or None


def _rates(fetchers: Fetchers, inputs: WeeklyInputs, bulletin: Optional[cbk_bulletin.Bulletin], on_event: Optional[Observer],
           problems: list[str]) -> dict[date, dict[str, Any]]:
    fetched = try_fetch(on_event, cbk_rates.SOURCE_NAME, fetchers.usd_rates, problems=problems) or {}
    typed_rates = {}
    if inputs.fi_book is not None:
        try:
            typed_rates = fi_workbook.read_exchange_rates(inputs.fi_book)
        except WorkbookError:
            typed_rates = {}
    out: dict[date, dict[str, Any]] = {}
    for day, value in fetched.items():
        out[day] = published(value, cbk_rates.SOURCE_NAME, second=typed_second(typed_rates.get(day), fi_workbook.SOURCE_NAME), decimals=2)
    for day, value in (bulletin.exchange_rates if bulletin else {}).items():
        out.setdefault(day, published(value, f"{cbk_bulletin.SOURCE_NAME}, Table 1"))
    for day, cell in typed_rates.items():
        out.setdefault(day, typed(cell, fi_workbook.SOURCE_NAME))
    return out


# ---------------------------------------------------------------------------
# 1. Indices
# ---------------------------------------------------------------------------

def _level(m: Market, key: str, when: str) -> Optional[dict[str, Any]]:
    """One index level as an input: ``when`` is "today", "last_week" or "year_open"."""
    week = m.week
    day = {"today": week.as_at, "last_week": week.previous_as_at, "year_open": m.year_open_day}[when]
    cell = (m.typed_indices or {}).get(key, {}).get(when)
    typed_reading = typed_second(cell, WB)
    # CBK first (Table 6 covers the Friday before to the Thursday, so never this Friday), then KCB IB, then the price list.
    cbk, why = _table_6(m, day, key) if day else (None, "")
    if cbk is not None:
        return published(cbk, f"{cbk_bulletin.SOURCE_NAME}, Table 6", second=typed_reading, decimals=2)
    # only the indices CBK publishes get a notice, and not the year open: Table 6 never covers January
    name = TABLE_6_NAMES.get(key) if when != "year_open" else None

    def fell_back(source: str, link: Optional[str] = None) -> None:
        if name:
            note_fallback(m.fallbacks, name, source, day, why, link)

    kcb_weekly = m.inputs.kcb_weekly
    if when != "year_open" and kcb_weekly is not None and key in kcb_weekly.indicators and kcb_weekly.report_date in week.report_dates \
            and kcb_weekly.previous_date in week.previous.report_dates:
        value = kcb_weekly.indicators[key]["current" if when == "today" else "previous"]
        fell_back(f"{kcb.SOURCE_NAME} weekly report")
        return published(value, f"{kcb.SOURCE_NAME} weekly report, {kcb_weekly.report_date.isoformat()}", second=typed_reading, decimals=2)
    daily = m.inputs.kcb_daily.get(day) if day else None
    if when != "year_open" and daily is not None and key in daily.indicators:
        fell_back(f"{kcb.SOURCE_NAME} daily report")
        return published(daily.indicators[key]["current"], f"{kcb.SOURCE_NAME} daily report, {day.isoformat()}",
                         second=typed_reading, decimals=2)
    box = m.boxes.get(day) if day else None
    if box is not None and key in box.values:
        fell_back("NSE daily price list", _price_list_url(day))
        return scanned(box.values[key], f"NSE daily price list of {day.isoformat()}", second=typed_reading, decimals=2,
                       check=_ocr_check(day, f"the {OCR_NAMES.get(key, key)} in its index box"))
    if cell is not None and cell.number is not None:
        return typed(cell, WB)
    return None


def _afx_second(m: Market, key: str, which: str) -> Optional[dict[str, Any]]:
    value = ((m.afx or {}).get(key) or {}).get(which)
    return None if value is None else {"value": value, "source": afx.SOURCE_NAME, "decimals": 1}


def indices_block(m: Market) -> dict[str, Any]:
    title = "Market Performance"
    figs = Figures()
    moves, ytds, missing = [], [], []
    for key, name in INDEX_NAMES.items():
        today, last, opened = _level(m, key, "today"), _level(m, key, "last_week"), _level(m, key, "year_open")
        if today is None or last is None:
            missing.append(name)
            continue
        w = figs.add(f"{key}_wow", f"{name} week-on-week change", PLAIN_PCT, 1, {"today": today, "last_week": last},
                     pct_change("today", "last_week"))
        figs.items[-1]["second"] = _afx_second(m, key, "wow")
        moves.append((figs.value(f"{key}_wow"), name, w))
        if opened is not None:
            y = figs.add(f"{key}_ytd", f"{name} year-to-date change", PLAIN_PCT, 1, {"today": today, "year_open": opened},
                         pct_change("today", "year_open"),
                         note=f"Year open: the close of {m.year_open_day.isoformat() if m.year_open_day else 'the year open in the workbook'}.")
            figs.items[-1]["second"] = _afx_second(m, key, "ytd")
            ytds.append((figs.value(f"{key}_ytd"), name, y))
    if not moves:
        return unavailable_block("indices", title, "No index levels for this Friday and the previous one were found: KCB IB's "
                                 "weekly report is not among this week's inputs, and neither the CBK bulletin, the NSE price list "
                                 "nor the equities workbook has them.", f"KCB IB's weekly report for the Friday. {UPLOAD}")
    moves.sort(key=lambda x: -abs(x[0]))
    ups = sum(1 for v, _, _ in moves if v > 0)
    downs = sum(1 for v, _, _ in moves if v < 0)
    names = join_names([n for _, n, _ in moves])
    values = join_names([d for _, _, d in moves])
    if ups == len(moves) or downs == len(moves):
        text = (f"During the week, the equities market was on {'an upward' if ups else 'a downward'} trajectory, with {names} "
                f"{'increasing' if ups else 'declining'} by {values}{', respectively' if len(moves) > 1 else ''}")
    else:
        each = join_names([f"{n} {direction(v, 'gaining', 'losing', 'unchanged')}"
                           + (f" by {d}" if v else "") for v, n, d in moves])
        text = f"During the week, the equities market recorded a mixed performance, with {each}"
    if ytds:
        ytds.sort(key=lambda x: -x[0])
        all_up, all_down = all(v > 0 for v, _, _ in ytds), all(v < 0 for v, _, _ in ytds)
        if all_up or all_down:
            text += (f", taking their YTD performance to {'gains' if all_up else 'losses'} of {join_names([d for _, _, d in ytds])} for "
                     f"{join_names([n for _, n, _ in ytds])}{' respectively' if len(ytds) > 1 else ''}")
        else:
            text += ", taking their YTD performance to " + join_names(
                [f"a {direction(v, 'gain', 'loss', 'change')} of {d} for {n}" for v, n, d in ytds])
    text += "."
    notes = []
    if missing:
        notes.append(f"Left out, because no level for both Fridays was found: {join_names(missing)}.")
    if m.afx is None:
        notes.append("afx.kwayisi.org shows only the latest close, so it confirms the OCR'd indices only when the section is "
                     "drafted on the Friday or over the weekend.")
    return computed_block("indices", title, text, figs.items,
                          sources=[{"name": f"{kcb.SOURCE_NAME} weekly report"}, {"name": nse_price_list.SOURCE_NAME, "url": nse_price_list.BASE},
                                   {"name": WB}], notes=notes)


def banking_block(m: Market) -> dict[str, Any]:
    title = "Market Performance: Banking Sector index"
    today, last = _level(m, "banking", "today"), _level(m, "banking", "last_week")
    if today is None or last is None:
        return unavailable_block("banking", title, "The Banking Sector index for this Friday and the previous one was not found: "
                                 "the NSE daily price lists could not be read and the equities workbook is not among this "
                                 "week's inputs.", f"nse.co.ke answering, or the {WB.lower()}. {UPLOAD}")
    figs = Figures()
    change = figs.add("banking_wow", "Banking Sector index week-on-week change", PLAIN_PCT, 1, {"today": today, "last_week": last},
                      pct_change("today", "last_week"))
    figs.items[-1]["second"] = _afx_second(m, "banking", "wow")
    now = figs.add("banking_level", f"Banking Sector index, {m.week.as_at:%A}", PLAIN, 1, {"today": today})
    was = figs.add("banking_previous", f"Banking Sector index, previous {m.week.previous_as_at:%A}", PLAIN, 1, {"last_week": last})
    moved = figs.value("banking_wow")
    text = (f"During the week, the banking sector index {direction(moved, 'increased', 'decreased', 'was unchanged')} by {change} to "
            f"{now} from the {was} recorded the previous week.")
    notes = []
    movers, why = [], ""
    if m.inputs.equities_book is None:
        why = m.inputs.analyst.unread(analyst.EQ) or "the workbook is not among this week's inputs"
    else:
        try:
            movers = sheet_movers(m)
        except WorkbookError as exc:
            why = str(exc)
    if why:
        movers = price_list_movers(m)
        notes += _price_list_notes(m, movers, why) if movers else [
            f"No stocks are named: {why}." if m.inputs.equities_book is not None else
            f"No stocks are named: they come from the {WB.lower()}'s '{equities_workbook.GAINERS_SHEET}' sheet, and {why}."]
    gainers, losers = ranked([x for x in movers if x.ticker in BANKS])
    if gainers or losers:
        down = moved < 0 if moved else len(losers) >= len(gainers)
        lead_word, (a, b), other_word, other = attribution(figs, gainers, losers, down, "bank_move")
        text += f" This is attributable to {lead_word} recorded by large cap stocks such as {a} of {b}."
        if other:
            text += (f" The performance was however {'supported' if lead_word == 'losses' else 'weighed down'} by "
                     f"{other_word} recorded by large-cap stocks such as {other[0]} of {other[1]}.")
    return computed_block("banking", title, text, figs.items,
                          sources=[{"name": nse_price_list.SOURCE_NAME, "url": nse_price_list.BASE}, {"name": WB}], notes=notes)


# ---------------------------------------------------------------------------
# Large caps
# ---------------------------------------------------------------------------

def sheet_movers(m: Market) -> list[Mover]:
    """The twelve large caps' weeks from the workbook's 'Gainers & Losers' prices, with KCB IB's change as each one's
    second reading.  WorkbookError, naming the sheet and the date, if the sheet cannot give them."""
    week, report = m.week, m.inputs.kcb_weekly
    rows = equities_workbook.read_gainers_losers(m.inputs.equities_book, week)
    src = f"{kcb.SOURCE_NAME} weekly report, {report.report_date.isoformat()}" if report else ""
    out = []
    for ticker, cells in rows:
        now, last = cells.values()      # the as-at day first, then the Friday before
        inputs = {"now": typed(now, WB), "last_week": typed(last, WB)}
        expr = pct_change("now", "last_week")
        stock = report.securities.get(KCB_TICKERS.get(ticker, ticker)) if report else None
        second = second_reading(stock["change_pct"], src) if stock else None
        out.append(Mover(ticker, SHEET_NAMES.get(ticker, ticker), evaluate(expr, inputs), inputs, expr, second))
    return out


def price_list_movers(m: Market) -> list[Mover]:
    """The same twelve large caps' weeks from the NSE daily price lists of the two Fridays; a stock either list does not
    give is left out, and the KCB IB daily report of the day, when uploaded, is each price's second reading."""
    week = m.week

    def price(ticker: str, day: date) -> Optional[dict[str, Any]]:
        value = m.boxes[day].prices.get(ticker) if day in m.boxes else None
        if value is None:
            return None
        report = m.inputs.kcb_daily.get(day)
        stock = report.securities.get(KCB_TICKERS.get(ticker, ticker)) if report else None
        return scanned(value, f"NSE daily price list of {day.isoformat()}, VWAP", decimals=2,
                       second=second_reading(stock["price"], f"{kcb.SOURCE_NAME} daily report, {day.isoformat()}") if stock else None,
                       check=_ocr_check(day, f"{SHEET_NAMES.get(ticker, ticker)}'s VWAP"))

    out = []
    for ticker in LARGE_CAPS.values():
        now, last = price(ticker, week.as_at), price(ticker, week.previous_as_at)
        if now is None or last is None:
            continue
        inputs, expr = {"now": now, "last_week": last}, pct_change("now", "last_week")
        out.append(Mover(ticker, SHEET_NAMES.get(ticker, ticker), evaluate(expr, inputs), inputs, expr))
    return out


def _price_list_notes(m: Market, movers: list[Mover], why: str) -> list[str]:
    absent = [SHEET_NAMES.get(t, t) for t in LARGE_CAPS.values() if t not in {x.ticker for x in movers}]
    return [f"{why[0].upper()}{why[1:].rstrip('.')}. The twelve large caps' prices are therefore read from the NSE daily price lists of the two "
            "Fridays (the VWAP, the close NSE prints): the same rule, up to three rises and up to three falls."] + (
            [f"Left out, because a price list did not give its price on both days: {join_names(absent)}."] if absent else [])


def ranked(movers: list[Mover]) -> tuple[list[Mover], list[Mover]]:
    """(up to three gainers, up to three losers).  A change of exactly zero is neither.  A tie on the unrounded change goes
    to a bank first, then alphabetically by the printed name (Ryan, 5 Nov 2026), at the cut-off too."""
    def tie(x: Mover) -> tuple[bool, str]:
        return x.ticker not in BANK_KEYS, x.name.casefold()

    gainers = sorted((x for x in movers if x.change > 0), key=lambda x: (-x.change, *tie(x)))[:3]
    losers = sorted((x for x in movers if x.change < 0), key=lambda x: (x.change, *tie(x)))[:3]
    return gainers, losers


def attribution(figs: Figures, gainers: list[Mover], losers: list[Mover], down: bool, prefix: str, flag: str = "") -> tuple[str, tuple[str, str], str, Optional[tuple[str, str]]]:
    """(lead word, (lead names, their changes), other word, (other names, their changes) or None), the losses leading
    when ``down``; an empty lead group swaps with the other."""
    lead, other = (losers, gainers) if down else (gainers, losers)
    lead_word, other_word = ("losses", "gains") if down else ("gains", "losses")
    if not lead:
        lead, other, lead_word, other_word = other, [], other_word, lead_word

    def listed(group: list[Mover]) -> tuple[str, str]:
        shown = []
        for x in group:
            first = flag if not figs.items else ""
            note = "; ".join(f for f in (first, BAMBURI_FLAG if x.ticker == "BAMB" else "") if f)
            shown.append(figs.add(f"{prefix}_{x.ticker}", f"{x.name} week-on-week change", PLAIN_PCT, 1, x.inputs, x.expr,
                                  flag=note))
            if x.second:
                figs.items[-1]["second"] = x.second
        return join_names([x.name for x in group]), join_names(shown) + (" respectively" if len(group) > 1 else "")

    return lead_word, listed(lead), other_word, listed(other) if other else None


def large_caps_block(m: Market) -> dict[str, Any]:
    title = "Market Performance: large-cap movers"
    form = m.inputs.analyst
    report = m.inputs.kcb_weekly
    names: list[Any] = []
    unknown: list[str] = []
    flag = ""
    movers: list[Mover] = []
    stale = ""
    if m.inputs.equities_book is not None:
        try:
            movers = sheet_movers(m)
        except WorkbookError as exc:
            stale = str(exc)
    listed = price_list_movers(m) if stale or (m.inputs.equities_book is None and report is None) else []
    if listed:
        movers = listed
        sources = [{"name": nse_price_list.SOURCE_NAME, "url": _price_list_url(day)} for day in (m.week.as_at, m.week.previous_as_at)]
        notes = _price_list_notes(m, movers, stale or form.unread(analyst.EQ) or "the equities workbook is not among this week's inputs")
    elif stale:
        return unavailable_block("large_caps", title, f"{WB}: {stale}.",
                                 f"The {WB.lower()} with its '{equities_workbook.GAINERS_SHEET}' sheet updated for the "
                                 f"week. {UPLOAD}")
    elif m.inputs.equities_book is not None:
        sources = [{"name": f"{WB}, '{equities_workbook.GAINERS_SHEET}'"}]
        notes = [f"The large caps and their prices are read from the {WB.lower()}'s '{equities_workbook.GAINERS_SHEET}' "
                 "sheet (the investments team's rule): up to three rises and up to three falls."]
        if report:
            sources.append({"name": f"{kcb.SOURCE_NAME} weekly report, {report.report_date.isoformat()}"})
        else:
            notes.append("KCB IB's weekly report is not among this week's inputs, so no change has a second reading.")
    else:
        if report is None:
            return unavailable_block("large_caps", title, *need_movers_source())
        names = form.field("large_caps")
        if not names:
            return unavailable_block("large_caps", title, *form.why(analyst.EQ, ["large_caps"]))
        src = f"{kcb.SOURCE_NAME} weekly report, {report.report_date.isoformat()}"
        movers = []
        for cell in names:
            name = " ".join(str(cell.value).split())
            ticker = LARGE_CAP_TICKERS.get(name.lower())
            stock = report.securities.get(ticker) if ticker else None
            if stock is None:
                unknown.append(name)
                continue
            movers.append(Mover(ticker, name, stock["change_pct"], {"change": published(stock["change_pct"], src)}))
        flag, sources = LARGE_CAP_FLAG, [{"name": src}]
        unread = form.unread(analyst.EQ)
        absent = unread[0].upper() + unread[1:] if unread else f"No {WB.lower()} is among this week's inputs"
        notes = [f"{absent}, so the movers are picked from the large-cap list by KCB IB's "
                 f"week-on-week changes, not from the workbook's '{equities_workbook.GAINERS_SHEET}' sheet.",
                 f"The large-cap list is the one typed under \"{analyst.FORM}\"." if analyst.is_typed(names[0]) else
                 "The large-cap list is read from the equities workbook ('Market PE & Dividend Yield')."]
    gainers, losers = ranked(movers)
    if not losers and not gainers:
        return unavailable_block("large_caps", title, "None of the large caps moved over the week, or none could be matched "
                                 "to a ticker.", "Check the large-cap list.")
    figs = Figures()
    nasi = next((f["value"] for f in (indices_block(m).get("figures") or []) if f["key"] == "nasi_wow"), None)
    down = (nasi < 0) if nasi is not None else len(losers) >= len(gainers)
    lead_word, (a, b), other_word, other = attribution(figs, gainers, losers, down, "move", flag)
    text = (f"The week-on-week equities market performance was mainly driven by {lead_word} recorded by large-cap stocks such as {a} of {b}.")
    if other:
        text += (f" The performance was however {'supported' if lead_word == 'losses' else 'weighed down'} by {other_word} "
                 f"recorded by large-cap stocks such as {other[0]} of {other[1]}.")
    if unknown:
        notes.append(f"Not matched to a ticker in KCB's report and left out: {join_names(unknown)}.")
    return computed_block("large_caps", title, text, figs.items, sources=sources + _typed_sources(m.inputs, *names),
                          notes=notes)


# ---------------------------------------------------------------------------
# Turnover and foreign flows
# ---------------------------------------------------------------------------

def _day_turnover(m: Market, day: date) -> Optional[dict[str, Any]]:
    """One day's equities turnover in KES as an input: the bulletin's Table 6, else KCB's daily report, else the price list."""
    daily = m.inputs.kcb_daily.get(day)
    bulletin_mn, why = _table_6(m, day, "equity_turnover_mn")
    bulletin_kes = bulletin_mn * 1_000_000 if bulletin_mn is not None else None
    box = m.boxes.get(day)
    ocr_kes = box.values.get("equity_turnover") if box is not None else None
    kcb_kes = daily.equities_turnover if daily is not None else None
    if bulletin_kes is not None:
        second = second_reading(kcb_kes, f"{kcb.SOURCE_NAME} daily report, {day.isoformat()}, trading stats") \
            if kcb_kes is not None else (second_reading(ocr_kes, nse_price_list.SOURCE_NAME) if ocr_kes is not None else None)
        return published(bulletin_kes, f"{cbk_bulletin.SOURCE_NAME}, Table 6", second=second, decimals=-4)
    if kcb_kes is not None:
        note_fallback(m.fallbacks, "Equities turnover", f"{kcb.SOURCE_NAME} daily report", day, why)
        second = second_reading(ocr_kes, nse_price_list.SOURCE_NAME) if ocr_kes is not None else None
        return published(kcb_kes, f"{kcb.SOURCE_NAME} daily report, {day.isoformat()}, trading stats", second=second, decimals=0)
    if ocr_kes is not None:
        note_fallback(m.fallbacks, "Equities turnover", "NSE daily price list", day, why, _price_list_url(day))
        return scanned(ocr_kes, f"NSE daily price list of {day.isoformat()}",
                       check=_ocr_check(day, "the equity turnover in its market summary"))
    return None


def _rate_on(m: Market, day: date) -> tuple[Optional[dict[str, Any]], Optional[date]]:
    """The day's own CBK rate, else the last one published before it (never a later one); with the date of the rate used."""
    if day in m.rates:
        return m.rates[day], day
    earlier = [d for d in m.rates if d < day]
    if not earlier:
        return None, None
    used = max(earlier)
    rate = m.rates[used]
    return {**rate, "source": f"{rate['source']}, rate of {used.isoformat()}, the last published before {day.isoformat()}"}, used


def _usd_week(m: Market, week: Week, kes_for: Callable[[date], Optional[dict[str, Any]]], prefix: str,
              notes: Optional[list[str]] = None) -> tuple[Optional[dict[str, dict]], Optional[list], list[date]]:
    """(inputs, the expression for the week's USD mn total, the days with no figure) for one week.

    A day with no CBK rate of its own uses the last rate published before it, and says so in ``notes``."""
    inputs: dict[str, dict] = {}
    terms, missing = [], []
    for n, day in enumerate(week.trading_days):
        kes = kes_for(day)
        rate, used = _rate_on(m, day) if kes is not None else (None, None)
        if kes is None or rate is None:
            missing.append(day)
            continue
        if used != day and notes is not None:
            notes.append(f"CBK published no rate for {day.isoformat()}; that day's figure is converted at the rate of "
                         f"{used.isoformat()}, the last published before it.")
        inputs[f"{prefix}kes_{n}"], inputs[f"{prefix}rate_{n}"] = kes, rate
        terms.append(["div", f"{prefix}kes_{n}", f"{prefix}rate_{n}"])
    if missing or not terms:
        return None, None, missing
    return inputs, ["div", ["sum", *terms], 1_000_000], missing


def _days(days: list[date]) -> str:
    return join_names([d.strftime("%A %d %B") for d in days])


def _ytd_from_issues(m: Market, figs: Figures, key: str, label: str, week_figure: str, inputs: dict[str, dict], expr: Any) -> str:
    """The running total last week's published issue carries plus this week's figure, recorded and flagged; "" when there is none."""
    if m.past is None or m.week.previous_as_at.year != m.week.as_at.year:
        return ""   # the running totals restart with the year
    parts, doubt = m.past.total_before(key, week_figure)
    if not parts:
        return ""
    before = {f"printed_{n}": published(value, where) for n, (value, where) in enumerate(parts)}
    flag = ("worked out from the total last week's issue prints to 1 dp plus this week's figure, so it can be 0.1 away from the "
            "team's running total: check it against theirs" + (f". {doubt}" if doubt else ""))
    return figs.add(key, label, PLAIN, 1, {**before, **inputs}, ["sum", *before, expr if expr is not None else next(iter(inputs))],
                    flag=flag)


def turnover_block(m: Market) -> dict[str, Any]:
    title = "Market Performance: equities turnover"
    week = m.week
    rate_notes: list[str] = []
    inputs, expr, missing = _usd_week(m, week, lambda d: _day_turnover(m, d), "", rate_notes)
    if inputs is None:
        need_rate = [d for d in missing if m.rates.get(d) is None and _day_turnover(m, d) is not None]
        why = (f"The CBK rate for {_days(need_rate)} was not found." if need_rate else
               f"No equities turnover was found for {_days(missing)}: KCB IB's daily report for the day is not among this week's "
               "inputs, the CBK bulletin's Table 6 does not cover it, and the NSE price list could not be read.")
        return unavailable_block("turnover", title, why, f"KCB IB's daily trading report for each missing day. {UPLOAD}")
    figs = Figures()
    book = m.inputs.equities_book
    form = m.inputs.analyst
    series = form.wb_turnover()
    now = figs.add("turnover", "Equities turnover over the week (USD mn)", PLAIN, 1, inputs, expr)
    if series is not None and series.total is not None:
        figs.items[-1]["second"] = {"value": series.total.number, "source": f"analyst input from {WB} {series.total.ref}", "decimals": 1}
    text = f"During the week, equities turnover stood at USD {now} mn"
    p_inputs, p_expr, p_missing = _usd_week(m, week.previous, lambda d: _day_turnover(m, d), "last_", rate_notes)
    if p_inputs is None and series is not None and len(series.history) >= 2 and series.history[-2][0] in week.previous.report_dates:
        # The previous week's own days are not all in this week's inputs: its typed weekly row is used instead.
        row = equities_workbook.read_turnover(book, week.previous).total
        if row is not None:
            p_inputs, p_expr = {"last_week": typed(row, WB)}, "last_week"
    if p_inputs is not None:
        was = figs.add("previous_turnover", "Equities turnover, previous week (USD mn)", PLAIN, 1, p_inputs, p_expr)
        change = figs.add("turnover_change", "Equities turnover, change on the previous week", PLAIN_PCT, 1, {**inputs, **p_inputs},
                          ["mul", ["sub", ["div", expr, p_expr], 1], 100])
        moved = figs.value("turnover_change")
        text = (f"During the week, equities turnover {direction(moved, 'increased', 'decreased', 'was unchanged')} by {change} to USD "
                f"{now} mn from USD {was} mn recorded the previous week")
    running = form.field("turnover_ytd")
    worked = None
    if running is not None:
        ytd = figs.add("turnover_ytd", "Year-to-date equities turnover (USD mn)", PLAIN, 1, {"ytd": typed(running, WB)})
        text += f", taking the YTD total turnover to USD {ytd} mn"
    else:
        worked = _ytd_from_issues(m, figs, "turnover_ytd", "Year-to-date equities turnover (USD mn)", "turnover", inputs, expr)
        if worked:
            text += f", taking the YTD total turnover to USD {worked} mn"
    text += "."
    notes = [f"Each day's equities turnover in KES is divided by that day's CBK rate; {week.days_note()}.", *rate_notes]
    if running is None and not worked:
        notes.append(f"The year-to-date total is left out: it is the analysts' running total, which is neither typed under "
                     f"\"{analyst.FORM}\" nor in an {WB.lower()} updated for this week.")
    return computed_block("turnover", title, text, figs.items,
                          sources=[{"name": f"{kcb.SOURCE_NAME} daily reports"}, {"name": f"{cbk_bulletin.SOURCE_NAME}, Table 6"},
                                   {"name": cbk_rates.SOURCE_NAME, "url": cbk_rates.PAGE}] + _typed_sources(m.inputs, running),
                          notes=notes)


def _day_flow(m: Market, day: date) -> Optional[dict[str, Any]]:
    report = m.inputs.kcb_weekly
    if report is not None and report.report_date in m.week.report_dates:
        flow = report.daily_foreign_flows.get(day.strftime("%A"))
        if flow is not None:
            daily = m.inputs.kcb_daily.get(day)
            second = None
            if daily is not None and "net_flows" in daily.indicators:
                second = second_reading(daily.indicators["net_flows"]["current"], f"{kcb.SOURCE_NAME} daily report, {day.isoformat()}")
            return published(flow["net"], f"{kcb.SOURCE_NAME} weekly report, daily foreign flows, {day.strftime('%A')}",
                             second=second, decimals=0)
    daily = m.inputs.kcb_daily.get(day)
    if daily is not None and "net_flows" in daily.indicators:
        return published(daily.indicators["net_flows"]["current"], f"{kcb.SOURCE_NAME} daily report, {day.isoformat()}")
    return None


def _position(value: float) -> str:
    return "net buying" if value > 0 else "net selling"


def _ordinal_word(n: int) -> str:
    words = ["", "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth", "eleventh",
             "twelfth"]
    return words[n] if n < len(words) else f"{n}th"


def _count_word(n: int) -> str:
    words = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]
    return words[n] if n < len(words) else str(n)


def _streak_lead(value: float, same: bool, count: int) -> str:
    """"remained" for a run that goes on, "became" for a change of direction, as #47 to #49.2026 print them."""
    who = f"{_position(value)[:-3]}ers"
    return (f"Foreign investors remained {who} for the {_ordinal_word(count)} consecutive week" if same else
            f"Foreign investors became {who} for the first time in {_count_word(count)} weeks")


def foreign_block(m: Market) -> dict[str, Any]:
    title = "Market Performance: foreign investors"
    week = m.week
    rate_notes: list[str] = []
    inputs, expr, missing = _usd_week(m, week, lambda d: _day_flow(m, d), "", rate_notes)
    form = m.inputs.analyst
    series = form.wb_foreign()
    from_sum = False
    if inputs is None:
        if series is not None and series.total is not None and series.total.number is not None:
            # No daily report to work the week's net from: the analysts' own weekly sum on the workbook's foreign positions sheet is the
            # figure, and the paragraph's notes say so. It is not worked out from the days, so nothing second-reads it.
            inputs, expr, from_sum = {"weekly_sum": typed(series.total, WB)}, None, True
        else:
            need_rate = [d for d in missing if m.rates.get(d) is None and _day_flow(m, d) is not None]
            if need_rate:
                why, fix = f"The CBK rate for {_days(need_rate)} was not found.", foreign_missing(_days(missing))[1]
            else:
                why, fix = foreign_missing(_days(missing))
            return unavailable_block("foreign", title, why, fix)
    figs = Figures()
    net = figs.add("net_flow", "Foreign investors' net position over the week (USD mn)", PLAIN, 1, inputs, expr)
    if series is not None and series.total is not None and not from_sum:
        figs.items[-1]["second"] = {"value": series.total.number, "source": f"analyst input from {WB} {series.total.ref}", "decimals": 1}
    value = figs.value("net_flow")
    notes = ([f"The week's net position is the analysts' weekly sum on the {WB.lower()}'s '{equities_workbook.FOREIGN_SHEET}' sheet: no "
              "daily KCB IB report was among this week's inputs, so it is not worked out from the days."] if from_sum else
             [f"Each day's net foreign flow in KES is divided by that day's CBK rate; {week.days_note()}.", *rate_notes])
    earlier = form.foreign_history()   # the analysts' weekly sums before this week: (the Friday, USD mn, its cell)
    on_form = any(analyst.is_typed(c) for _, _, c in earlier)
    previous = earlier[-1] if earlier and earlier[-1][0] in week.previous.report_dates else None
    last = m.past.at(0) if previous is None and not earlier and m.past is not None else None
    if last is not None and last.net is not None:
        was = figs.add("previous_net_flow", "Foreign investors' net position, previous week (USD mn)", PLAIN, 1,
                       {"last_week": published(last.net, last.name)})
        weeks = m.past.streak()
        same = (last.net > 0) == (value > 0)
        if weeks is None:
            lead = f"During the week, foreign investors recorded a {_position(value)} position of USD {net} mn"
            notes.append("The streak is left out: the last published issues do not say how long it is.")
        else:
            lead = _streak_lead(value, same, weeks + 1) + f" with a {_position(value)} position of USD {net} mn"
            notes.append(f"Streak: the published issues give {weeks} {'week' if weeks == 1 else 'weeks'} of {_position(last.net)} up to last week; "
                         "check it against the team's own sheet.")
        text = f"{lead}, from a {_position(last.net)} position of USD {was} mn recorded the previous week"
    elif previous is None:
        text = f"During the week, foreign investors recorded a {_position(value)} position of USD {net} mn"
        notes.append(f"The previous week and the streak are left out: they come from the analysts' weekly sums, typed under "
                     f"\"{analyst.FORM}\" or in the {WB.lower()}.")
    else:
        prev_in = {"last_week": typed(previous[2], WB)} if previous[2] is not None else {"last_week": {"value": previous[1], "origin": ANALYST,
                                                                                               "source": f"analyst input from {WB} '{equities_workbook.FOREIGN_SHEET}' weekly sum"}}
        was = figs.add("previous_net_flow", "Foreign investors' net position, previous week (USD mn)", PLAIN, 1, prev_in)
        same = (previous[1] > 0) == (value > 0)
        # Count back to the last change of direction: the streak when last week went the same way, else the gap.
        count, reached = 1, False
        for _, total, _ in reversed(earlier):
            if ((total > 0) == (value > 0)) != same:
                reached = True
                break
            count += 1
        if on_form and not reached:
            # Typed sums that stop before the change of direction cannot say how long the run is; none is made up.
            lead = f"During the week, foreign investors recorded a {_position(value)} position of USD {net} mn"
            text = f"{lead}, from a {_position(previous[1])} position of USD {was} mn recorded the previous week"
            notes.append(f"The streak is left out: the weekly positions typed under \"{analyst.FORM}\" do not reach back to the "
                         "last change of direction. Add earlier weeks to state it.")
        else:
            if same:
                lead = _streak_lead(value, True, count)
                notes.append(f"Streak: {count} consecutive weeks of {_position(value)}, counted from the analysts' weekly sums.")
            else:
                lead = _streak_lead(value, False, count)
                notes.append(f"The last week of {_position(value)} before this one was {count} weeks ago, counted from the "
                             "analysts' weekly sums.")
            text = (f"{lead} with a {_position(value)} position of USD {net} mn, from a {_position(previous[1])} position of USD {was} mn "
                    "recorded the previous week")
    running = form.field("foreign_ytd")
    if running is not None:
        ytd = figs.add("net_flow_ytd", "Year-to-date foreign net position (USD mn)", PLAIN, 1, {"ytd": typed(running, WB)})
        text += f", taking the YTD foreign {_position(running.number)} position to USD {ytd} mn"
        prior = form.field("foreign_prior_year")
        if prior is not None:
            was_year = figs.add("net_flow_prior_year", f"Foreign net position recorded in {week.as_at.year - 1} (USD mn)", PLAIN, 1,
                                {"prior_year": typed(prior, WB)},
                                note=("Typed on the weekly form." if analyst.is_typed(prior) else
                                      "The running total on the last weekly row before the workbook's count restarted for this year."))
            text += f", compared to a {_position(prior.number)} position of USD {was_year} mn recorded in {week.as_at.year - 1}"
    else:
        worked = _ytd_from_issues(m, figs, "net_flow_ytd", "Year-to-date foreign net position (USD mn)", "net", inputs, expr)
        if worked:
            text += f", taking the YTD foreign {_position(figs.value('net_flow_ytd'))} position to USD {worked} mn"
            total, where, doubt = m.past.prior_year()
            if total is not None:
                was_year = figs.add("net_flow_prior_year", f"Foreign net position recorded in {week.as_at.year - 1} (USD mn)", PLAIN, 1,
                                    {"prior_year": published(total, where)}, flag=doubt)
                text += f", compared to a {_position(total)} position of USD {was_year} mn recorded in {week.as_at.year - 1}"
    text += "."
    sources = [] if from_sum else [{"name": f"{kcb.SOURCE_NAME} weekly report"}, {"name": cbk_rates.SOURCE_NAME, "url": cbk_rates.PAGE}]
    return computed_block("foreign", title, text, figs.items,
                          sources=sources + _typed_sources(m.inputs, running, *(c for _, _, c in earlier)), notes=notes)


# ---------------------------------------------------------------------------
# The banking ETF
# ---------------------------------------------------------------------------

def etf_block(m: Market, prices: dict[date, dict[str, float]]) -> Optional[dict[str, Any]]:
    """The WSA Banking Index ETF's VWAP against its NAV on the week's last day and on the Friday before (its first trading day
    in the week it listed), as #49.2026 prints them.  None when the manager has no figures for both days."""
    days = [d for d in prices if d <= m.week.as_at]
    start = m.week.previous_as_at if m.week.previous_as_at in prices else next((d for d in days if d > m.week.previous_as_at), None)
    if m.week.as_at not in prices or start is None or start == m.week.as_at:
        return None
    figs = Figures()

    def on(day: date, when: str, label: str) -> tuple[str, str, str]:
        seen = m.boxes[day].prices.get("WSAB") if day in m.boxes else None
        vwap = {"vwap": published(prices[day]["vwap"], etf_prices.SOURCE_NAME, decimals=2,
                                  second=second_reading(seen, f"{nse_price_list.SOURCE_NAME} of {day.isoformat()}") if seen else None)}
        nav = {"nav": published(prices[day]["nav"], etf_prices.SOURCE_NAME)}
        return (figs.add(f"{when}_vwap", f"WSA Banking Index ETF VWAP, {label}", PLAIN, 1, vwap),
                figs.add(f"{when}_nav", f"WSA Banking Index ETF NAV per unit, {label}", PLAIN, 2, nav),
                figs.add(f"{when}_premium", f"WSA Banking Index ETF VWAP against NAV, {label}", PLAIN_PCT, 1, {**vwap, **nav},
                         pct_change("vwap", "nav")))

    then, now = ordinal(start), ordinal(m.week.as_at)
    a_vwap, a_nav, a_gap = on(start, "start", then)
    b_vwap, b_nav, b_gap = on(m.week.as_at, "end", now)
    was, is_ = figs.value("start_premium"), figs.value("end_premium")
    side = lambda v: "discount" if v < 0 else "premium"   # noqa: E731
    moved = direction(prices[m.week.as_at]["vwap"] - prices[start]["vwap"], "risen to", "declined to", "remained at")
    if side(was) != side(is_):
        tail = f"a {side(is_)} of {b_gap}"
    else:
        tail = f"{direction(abs(is_) - abs(was), 'widening', 'narrowing', 'leaving')} the {side(is_)} {'at' if abs(is_) == abs(was) else 'to'} {b_gap}"
    text = (f"On {then}, the units of the WSA Banking Index ETF (WSAB.E0000) recorded a volume-weighted average price (VWAP) of "
            f"Kshs {a_vwap} against a Net Asset Value (NAV) of Kshs {a_nav}, representing a {side(was)} of {a_gap}. By {now}, the VWAP "
            f"had {moved} Kshs {b_vwap}, while NAV stood at Kshs {b_nav}, {tail}.")
    return computed_block("etf", "WSA Banking Index ETF: price against NAV", text, figs.items,
                          sources=[{"name": etf_prices.SOURCE_NAME, "url": etf_prices.PAGE}],
                          notes=["The premium is worked out from the NAV as the fund manager publishes it (4 decimals), not the 2 printed."])


# ---------------------------------------------------------------------------
# Valuation
# ---------------------------------------------------------------------------

def valuation_block(m: Market) -> dict[str, Any]:
    title = "Market Performance: valuation"
    form = m.inputs.analyst
    keys = ("pe", "pe_average", "dividend_yield", "dividend_yield_average")
    cells = {key: form.field(key) for key in keys}
    missing = [key for key in keys if cells[key] is None]
    if missing:
        return unavailable_block("valuation", title, *form.why(analyst.EQ, missing))
    v = form.wb_valuation()   # the workbook's own cross-checks (its averages worked out again, its PEG cell), when uploaded

    def average(key: str, scale: float = 1.0) -> dict[str, Any]:
        worked = v.get(f"{key}_recomputed")
        second = None
        if worked is not None:
            second = second_reading(worked[0] * scale, f"the average of {worked[1]} figures in {worked[2]}, worked out by the tool", ANALYST)
        return typed(cells[key], WB, scale=scale, second=second, decimals=6)

    figs = Figures()
    pe_in = {"pe": typed(cells["pe"], WB)}
    pe_avg_in = {"pe_average": average("pe_average")}
    dy_in = {"dividend_yield": typed(cells["dividend_yield"], WB, scale=100)}
    dy_avg_in = {"dividend_yield_average": average("dividend_yield_average", 100)}
    pe = figs.add("pe", "Market P/E", MULTIPLE, 1, pe_in, note=PE_FLAG)
    gap = figs.add("pe_vs_average", "P/E against its historical average", PLAIN_PCT, 1, {**pe_in, **pe_avg_in}, pct_change("pe", "pe_average"))
    pe_avg = figs.add("pe_average", "Historical average P/E", MULTIPLE, 1, pe_avg_in)
    dy = figs.add("dividend_yield", "Market dividend yield", PLAIN_PCT, 1, dy_in)
    dy_gap = figs.add("dividend_yield_vs_average", "Dividend yield against its historical average", POINTS, 1, {**dy_in, **dy_avg_in},
                      ["sub", "dividend_yield", "dividend_yield_average"])
    dy_avg = figs.add("dividend_yield_average", "Historical average dividend yield", PLAIN_PCT, 1, dy_avg_in)
    peg = figs.add("peg", "NASI PEG ratio", MULTIPLE, 1, dict(pe_in), ["div", "pe", equities_workbook.PEG_GROWTH],
                   note=f"The P/E divided by a fixed {equities_workbook.PEG_GROWTH} (the equities team's rule).")
    if v.get("peg_sheet") is not None and v["peg_sheet"].number is not None:
        figs.items[-1]["second"] = {"value": v["peg_sheet"].number, "source": f"analyst input from {WB} {v['peg_sheet'].ref}", "decimals": 4}
    text = (f"The market is currently trading at a price to earnings ratio (P/E) of {pe}, {gap} "
            f"{direction(figs.value('pe_vs_average'), 'above', 'below', 'in line with')} the historical average of {pe_avg}, and a "
            f"dividend yield of {dy}, {dy_gap} {direction(figs.value('dividend_yield_vs_average'), 'above', 'below', 'in line with')} "
            f"the historical average of {dy_avg}. Key to note, NASI’s PEG ratio currently stands at {peg}{_peg_reading(figs.value('peg'))}. "
            f"{PEG_TEXT}")
    return computed_block("valuation", title, text, figs.items, sources=_typed_sources(m.inputs, *cells.values()))


# ---------------------------------------------------------------------------
# 2. Universe of Coverage
# ---------------------------------------------------------------------------

def recommendation(upside_pct: float) -> Optional[str]:
    """The workbook's rule.  It returns nothing for an upside between 0% and 0.1%; neither does this."""
    if upside_pct >= 20:
        return "Buy"
    if upside_pct >= 10:
        return "Accumulate"
    if upside_pct >= 5:
        return "Hold"
    if upside_pct >= 0.1:
        return "Lighten"
    if upside_pct <= 0:
        return "Sell"
    return None


_UPSIDE = ["mul", ["add", ["div", "dps", "price"], ["sub", ["div", "target", "price"], 1]], 100]


def universe_block(m: Market, warnings: list[str]) -> dict[str, Any]:
    title = "Cytonn Report: Equities Universe of Coverage"
    form = m.inputs.analyst
    data = form.universe()
    if data is None:
        return unavailable_block("universe_of_coverage", title, *form.why(analyst.EQ, ["universe"]))
    if data["month_end"] is None:
        return unavailable_block("universe_of_coverage", title, *form.why(analyst.EQ, ["universe_month_end"]))
    warnings += data.get("warnings", [])
    week = m.week
    labels = {c.key: c.label.lower() for c in analyst.TABLES["universe"].columns}
    columns = [
        {"key": "company", "label": "Company", "fmt": TEXT},
        {"key": "last_price", "label": f"Price as at {week.previous_as_at.strftime('%d/%m/%Y')}", "fmt": PRICE, "decimals": 1},
        {"key": "price", "label": f"Price as at {week.as_at.strftime('%d/%m/%Y')}", "fmt": PRICE, "decimals": 1},
        {"key": "wow", "label": "w/w change", "fmt": PCT, "decimals": 1, "expr": pct_change("price", "last_price")},
        {"key": "mom", "label": "m/m change", "fmt": PCT, "decimals": 1, "expr": pct_change("price", "month_end_price")},
        {"key": "ytd", "label": "YTD Change", "fmt": PCT, "decimals": 1, "expr": pct_change("price", "year_open")},
        {"key": "year_open", "label": f"Year Open {week.as_at.year}", "fmt": PRICE, "decimals": 1},
        {"key": "target", "label": "Target Price*", "fmt": PRICE, "decimals": 1},
        {"key": "dividend_yield", "label": "Dividend Yield***", "fmt": PCT, "decimals": 1, "expr": ["mul", ["div", "dps", "price"], 100]},
        {"key": "upside", "label": "Upside/ Downside**", "fmt": PCT, "decimals": 1, "expr": _UPSIDE},
        {"key": "ptbv", "label": "P/TBv Multiple", "fmt": MULTIPLE, "decimals": 1, "expr": ["div", "price", ["div", "tbv_bn", "shares_bn"]]},
        {"key": "recommendation", "label": "Recommendation", "fmt": TEXT},
    ]
    rows = []
    seconds = []
    for c in data["companies"]:
        raw = {k: c[k].number for k in ("price", "last_price", "month_end_price", "year_open", "target", "dps", "shares_bn", "tbv_bn")}
        name = " ".join(str(c["company"].value).split())
        on_form = analyst.is_typed(c["company"])
        gaps = [k for k, v in raw.items() if v is None or (k in ("price", "last_price", "month_end_price", "year_open", "shares_bn", "tbv_bn") and not v)]
        if gaps and on_form:
            rows.append({"company": name, "error": f"no usable {', '.join(labels[k] for k in gaps)} for {name}: type "
                                                   f"{'it' if len(gaps) == 1 else 'them'} under \"{analyst.FORM}\""})
            continue
        if gaps:
            rows.append({"company": name, "error": f"{WB} '{equities_workbook.UNIVERSE_SHEET}' has no usable {', '.join(gaps)} for {name} (row {c['price'].row})"})
            continue
        row: dict[str, Any] = {"company": name, **raw}
        # Worked out exactly (decimal arithmetic), as the checker does, so a figure on a rounding
        # boundary (399.0 against 400.0 is -0.25%) rounds the same way in both.
        for col in columns:
            if col.get("expr") is not None:
                row[col["key"]] = float(evaluate(col["expr"], raw))
        rec = recommendation(row["upside"])
        row["recommendation"] = rec or ""
        if rec is None:
            row["incomplete"] = {"recommendation": "the workbook's rule gives no recommendation for an upside between 0% and 0.1%; "
                                                   "the analysts must give one"}
        if on_form:
            # A typed row: a cell left empty on the form is KCB IB's price, a stored week's, or the uploaded
            # workbook's, and the note says which.
            others: dict[str, list[str]] = {}
            for k in raw:
                if not analyst.is_typed(c[k]):
                    where = (c[k].source if isinstance(c[k], analyst.Reading) else
                             f"{WB} '{equities_workbook.UNIVERSE_SHEET}' row {c[k].row}")
                    others.setdefault(where, []).append(labels[k])
            row["_note"] = (f"Not auto-verified: {c['company'].source}"
                            + "".join(f"; {', '.join(keys)} from {where}" for where, keys in others.items())
                            + ". The changes, yield, upside and multiple are worked out again from them; the typed values are "
                              "not checked.")
            seconds += [{"row": name, "column": k, "source": typed_source(c[k].other, WB), "value": c[k].other.number}
                        for k in ("last_price", "price", "year_open", "target") if getattr(c[k], "other", None) is not None]
            rows.append(row)
            continue
        friday = form.kcb_price(name)
        if friday is not None:   # KCB IB's published price for the Friday, beside the workbook's typed one
            seconds.append({"row": name, "column": "price", "source": friday.source, "value": friday.number})
        row["_note"] = (f"Not auto-verified: analyst input from {WB} '{equities_workbook.UNIVERSE_SHEET}' row {c['price'].row} "
                        f"(prices {c['last_price'].a1} and {c['price'].a1}, month-end {c['month_end_price'].a1}, Year Open "
                        f"{c['year_open'].a1}, target {c['target'].a1}, DPS {c['dps'].a1}, tangible book {c['tbv_bn'].a1}, shares "
                        f"{c['shares_bn'].a1}). The changes, yield, upside and multiple are worked out again from them; the typed "
                        "values are not checked.")
        rows.append(row)
    rows.sort(key=lambda r: -(r.get("upside") if r.get("upside") is not None else float("-inf")))
    block = table_block("universe_of_coverage", title, columns, rows, "company", "company",
                        {"name": f"{analyst.FORM}, Universe of Coverage" if data["typed"] else f"{WB}, '{equities_workbook.UNIVERSE_SHEET}'",
                         "url": None, "as_of": week.as_at.isoformat()})
    block["row_origin"] = ANALYST
    block["second_sources"] = seconds   # a typed price or target that differs from the uploaded workbook's
    block["footnotes"] = list(FOOTNOTES)
    typed_base = analyst.is_typed(form.field("universe_month_end")) and data["typed"]
    block["notes"] = [f"m/m change is against the close of {data['month_end'].strftime('%d/%m/%Y')}, "
                      + ("the month-end date typed on the form." if typed_base else
                         "the previous month's last price column in the workbook.")]
    if (week.as_at.replace(day=1) - data["month_end"]).days > 5:
        warnings.append(f"Universe of Coverage: the m/m base is the {data['month_end'].isoformat()} close, which is "
                        "not the previous month's last trading day; check the m/m column.")
    return block


# ---------------------------------------------------------------------------
# The section
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Suggested running totals (a prefill for the weekly analyst inputs form; never used unconfirmed)
# ---------------------------------------------------------------------------

def running_total_suggestions(inputs: WeeklyInputs, usd_rates: Callable[[], dict[date, float]], db_path: Optional[Any] = None) -> dict[str, dict[str, str]]:
    """For the year-to-date turnover and foreign net position: last week's saved total plus this week's figure.

    This week's figure is the one the section itself works out (each day's KES figure from KCB
    IB or the CBK bulletin over that day's CBK rate, Monday to Friday; no OCR reading is used).
    Returns, per form field, {"value", "note"} with the working, or {"reason"} saying why none
    can be worked out.  Nothing is stored here, and a suggestion is only ever a prefill.
    """
    week = inputs.week
    last_week = WeeklyInputs(week.previous, inputs.root)
    stamp = week.previous_friday.isoformat()
    problems: list[str] = []
    bulletin = inputs.bulletin
    market = Market(week=week, inputs=inputs, bulletin=bulletin, boxes={}, year_open_day=None, afx=None, typed_indices=None,
                    rates=_rates(Fetchers(usd_rates=usd_rates), inputs, bulletin, None, problems))
    out: dict[str, dict[str, str]] = {}
    for key, day_figure, what in (
            ("turnover_ytd", _day_turnover, "equities turnover (KCB IB's daily reports and the CBK bulletin's Table 6)"),
            ("foreign_ytd", _day_flow, "net foreign flows (KCB IB's weekly report)")):
        label = analyst.FIELDS[key].label
        if week.previous_as_at.year != week.as_at.year:
            out[key] = {"reason": f"{label}: the running total restarts with the year, so last week's is not carried into it. "
                                  "Type this week's total, the year so far, yourself."}
            continue
        before = history_reads.running_before(week, history_weekly.FIELD_SERIES[key], last_week.analyst.field(key), db_path)
        if before is None or before.number is None:
            held = key in analyst.read_form(week.previous, inputs.root)["fields"]   # there, but carried or suggested and never confirmed
            out[key] = {"reason": f"{label}: no total is saved for the week ending {stamp} to add this week's figure to. " + (
                "That week's form holds one, but it was never confirmed, so it is not used: confirm it on that week's form, "
                "or type this week's total yourself." if held else
                "Neither that week's form nor an equities workbook uploaded for that week holds one. Type this week's total "
                "yourself; once it is saved, next week's suggestion can start from it.")}
            continue
        figures, expr, missing = _usd_week(market, week, lambda d, f=day_figure: f(market, d), "")
        if figures is None:
            out[key] = {"reason": f"{label}: this week's figure cannot be worked out: no {what.split(' (')[0]} or CBK rate for "
                                  f"{_days(missing)}. Upload what is missing under \"This week's inputs\" and try again, or "
                                  "type this week's total yourself."}
            continue
        this_week = evaluate(expr, figures)
        total = round_half_up(evaluate(["add", "before", "week"], {"before": before.number, "week": float(this_week)}), 4)
        out[key] = {"value": f"{total:f}", "note": (
            f"Suggested: {before.number:,.4f} saved for the week ending {stamp} + {this_week:,.4f} worked out for this week "
            f"from {what}, each day over that day's CBK rate = {total:,.4f} USD mn. Check it and confirm.")}
    return out


def equities_outlook_text(paragraphs: list[str]) -> Optional[str]:
    """The previous issue's closing outlook: its last paragraph, when it opens "We maintain" or "We are"."""
    for p in reversed(paragraphs[-4:]):
        if p.lower().startswith(("we maintain", "we are ", "we remain")):
            return p
    return None


def compose_summary(blocks: list[dict[str, Any]], limit: int = 3000) -> str:
    by = {b["id"]: b["body_md"] for b in blocks if b["kind"] == "computed"}
    # one item each, as #49.2026's summary pairs them
    lead = [" ".join(by[i] for i in item if by.get(i))
            for item in (("indices", "large_caps"), ("banking",), ("turnover", "foreign"), ("etf",))]
    first_piece = next((b for b in blocks if b["kind"] == "narrative" and not b.get("part")), None)
    if first_piece is not None:
        lead.append(first_piece.get("body_md", "").split("\n\n")[0])
    out: list[str] = []
    for p in lead:
        if p and sum(len(x) for x in out) + len(p) <= limit:
            out.append(p)
    return "\n\n".join(out)


def build_equities_weekly_review(
    week_ending: Optional[date] = None,
    provider: Optional[NarrativeProvider] = None,
    today: Optional[date] = None,
    inputs: Optional[WeeklyInputs] = None,
    fetchers: Optional[Fetchers] = None,
    on_event: Optional[Observer] = None,
    draft: Optional[Callable[..., dict[str, Any]]] = None,
    inputs_root: Optional[Any] = None,
) -> CoordinatorReview:
    """Read the week's inputs, fetch what is published, work out the section, draft its highlights, check it.

    A missing input or a source that does not answer never fails the draft: the part that
    needed it is an ``unavailable`` block naming it.  Provider errors propagate.
    """
    today = today or date.today()
    week = week_for(week_ending, today)
    inputs = inputs or WeeklyInputs(week, inputs_root)
    week = week.with_as_at(inputs.week.as_at_set)   # the as-at date the analyst set for the week, if any
    fetchers = fetchers or Fetchers()
    problems: list[str] = []
    warnings: list[str] = [week.holiday_note] if week.holiday_note else []
    notices: list[dict[str, Any]] = []   # the bulletin's refused tables as fields; their sentences are in ``warnings`` too

    bulletin = inputs.bulletin
    if bulletin is None:
        fetched = try_fetch(on_event, "CBK Weekly Bulletin", fetch_week_bulletin, fetchers.bulletin, week, problems=problems)
        if fetched is not None:
            try:
                bulletin = cbk_bulletin.parse_bulletin(fetched[0])
            except Exception as exc:  # noqa: BLE001
                problems.append(f"CBK Weekly Bulletin: {cbk_bulletin.refused(exc, fetched[0], week.ending)}")
    if bulletin is not None:   # the two tables this section reads: one left out is said here, never passed over
        warnings += [why for table, why in bulletin.unavailable.items() if table in ("Table 1", "Table 6")]
        notices += [n for n in bulletin.notices if n["location"] in ("Table 1", "Table 6")]
    typed_indices = None
    if inputs.equities_book is not None:
        try:
            typed_indices = equities_workbook.read_indices(inputs.equities_book, week.as_at.year)
        except WorkbookError as exc:
            warnings.append(f"Index levels in the workbook were not read: {exc}")
    boxes: dict[date, nse_price_list.IndexBox] = {}
    for day in (week.as_at, week.previous_as_at):
        box = _box(fetchers, inputs, day, on_event, problems)
        if box is not None:
            boxes[day] = box
            warnings += [f"NSE daily price list of {day.isoformat()}: {p}" for p in box.problems]
    year_open_day, year_box = _year_open(fetchers, inputs, week.as_at.year, on_event, problems)
    if year_open_day is not None and year_box is not None:
        boxes[year_open_day] = year_box
    market = Market(week=week, inputs=inputs, bulletin=bulletin,
                    rates=_rates(fetchers, inputs, bulletin, on_event, problems), boxes=boxes, year_open_day=year_open_day,
                    afx=_afx_changes(fetchers, week, today, on_event), typed_indices=typed_indices)
    # A day with neither a KCB daily report nor a bulletin row is read from that day's price list.
    for wk in (week, week.previous):
        for day in wk.trading_days:
            if day not in boxes and day not in inputs.kcb_daily and not any(r["date"] == day for r in (bulletin.market if bulletin else [])):
                box = _box(fetchers, inputs, day, on_event, problems)
                if box is not None:
                    boxes[day] = box
    issue = try_fetch(on_event, "Previous issue on cytonnreport.com", fetchers.previous_issue, week.ending,
                      inputs.notes.get("previous_issue"), problems=problems)

    market.past = PastIssues(week.previous_friday, issue, lambda day: try_fetch(
        on_event, f"Published issue of the week before {day.isoformat()}", fetchers.previous_issue, day, None))
    etf = etf_block(market, try_fetch(on_event, etf_prices.SOURCE_NAME, fetchers.etf_prices, problems=problems) or {})

    valuation = valuation_block(market)
    quoted = {f["key"]: f["display"] for f in valuation.get("figures", [])}   # what the draft prints beside the charts
    unread = inputs.analyst.unread(analyst.EQ)
    need = ((f"{unread[0].upper()}{unread[1:]}; the chart is drawn from its history, which the weekly analyst inputs form does not "
             "hold.", NEED_WORKBOOK_FOR_CHARTS[1]) if unread else NEED_WORKBOOK_FOR_CHARTS)
    charts, chart_files = chart_blocks(inputs.equities_book, WB, week.as_at, quoted, need, on_event)
    blocks: list[dict[str, Any]] = [indices_block(market), large_caps_block(market), banking_block(market),
                                    turnover_block(market), foreign_block(market), valuation, *charts,
                                    universe_block(market, warnings)] + ([etf] if etf else [])
    notices += fallback_notices(market.fallbacks)
    drafted = (draft or draft_pieces)(BRIEFS, N_HIGHLIGHTS, provider=provider, today=today,
                                      window=(week.ending - timedelta(days=6), week.ending), on_event=on_event,
                                      earlier=previous_issue.digest(issue, "equities"))
    blocks += [narrative_block(f"highlight_{p['brief_id']}", p) for p in drafted["pieces"]]
    company_blocks, company_warnings = companies.part(week.ending, (week.ending - timedelta(days=6), week.ending), today,
                                                      provider, drafted["pieces"], on_event)
    blocks += company_blocks
    blocks.append(_carried(issue, "outlook", "Equities outlook (closing paragraph)", equities_outlook_text, ("equities",)))

    content = {
        "section": SECTION, "title": TITLE, "week_ending": week.ending.isoformat(),
        "week_start": drafted["week_start"], "week_end": drafted["week_end"],
        "blocks": numbered(blocks), "pieces_found": len(drafted["pieces"]), "pieces_expected": N_HIGHLIGHTS,
        "shortfall": drafted["shortfall"],
        "warnings": list(drafted["warnings"]) + company_warnings + warnings + inputs.hidden_sheet_lines() + inputs.analyst.stale_lines()
                    + inputs.analyst.difference_lines() + problems,
        "notices": notices,
        "chart_notes": list(CHARTS), "chart_reference": CHART_REFERENCE, "chart_after": CHART_AFTER,
        "summary": compose_summary(blocks),
    }
    report_blocks(on_event, content)
    review = build_review(content, check_section(content, on_event))
    attach_chart_files(review, chart_files)   # written under the run id once the review is saved
    return review
