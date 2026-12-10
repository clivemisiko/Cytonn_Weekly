from __future__ import annotations

import re
from datetime import date, timedelta
from io import BytesIO
from typing import Any, Optional

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from cytonn_weekly.common.formatting import round_half_up
from cytonn_weekly.fixed_income import cbk_auctions
from cytonn_weekly.fixed_income import weekly as fiw
from cytonn_weekly.fixed_income.notice_progress import Progress
from cytonn_weekly.weekly.prose import join_names
from cytonn_weekly.weekly.week import week_for

BLUE, GREEN, YELLOW = "0070C0", "006C5B", "FFFF00"
FONT = "Calibri"
SOURCE_FOR_TAX = "the CBK results"
KINDS = ("primary", "switch")

_ONES = ["", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen",
         "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = {20: "twenty", 30: "thirty", 40: "forty"}
_BILL_CODE = re.compile(r"\b\d{4}/\d{2,3}\b")


def year_word(years: Optional[float]) -> Optional[str]:
    """"fifteen" for a 15-year bond; None when the code gives no whole number of years up to 49."""
    if years is None or years != int(years) or not 1 <= years <= 49:
        return None
    n = int(years)
    if n < 20:
        return _ONES[n]
    tens, ones = n - n % 10, n % 10
    return _TENS[tens] + (f"-{_ONES[ones]}" if ones else "")


def mn(value: Optional[float]) -> str:
    return "" if value is None else f"{round_half_up(value, 1):,.1f}"


def pct(value: Optional[float]) -> str:
    return "" if value is None else f"{round_half_up(value, 1):.1f}%"


def bn(value_mn: Optional[float]) -> str:
    return f"{round_half_up(value_mn / 1000, 1):,.1f}"


def short_date(day: date) -> str:
    return f"{day.day}-{day:%b}-{day:%y}"


def due_date(text: Optional[str]) -> str:
    slashed = re.match(r"^(\d{1,2})/(\d{2})/(\d{4})$", (text or "").strip())
    if slashed:
        return short_date(date(int(slashed.group(3)), int(slashed.group(2)), int(slashed.group(1))))
    m = re.match(r"^(\d{1,2})[-/ ]([A-Za-z]{3})[A-Za-z]*[-/ ](\d{2,4})$", (text or "").strip())
    if not m:
        return text or ""
    year = m.group(3)[-2:]
    return f"{int(m.group(1))}-{m.group(2).title()}-{year}"


def source_phrase(source: Optional[str]) -> Optional[str]:
    """"T-Bills 2696/091, 2657/182 and 2585/364, and FXD1/2023/005", read from the switch results' SOURCE SECURITIES line."""
    if not source:
        return None
    bonds = cbk_auctions._BOND_CODE_ANY.findall(source)
    bills = [b for b in _BILL_CODE.findall(re.sub(cbk_auctions._BOND_CODE_ANY, " ", source))]
    parts = []
    if bills:
        parts.append(("T-Bill " if len(bills) == 1 else "T-Bills ") + join_names(bills))
    if bonds:
        parts.append(join_names(bonds))
    return ", and ".join(parts) or None


def _bond_phrase(rows: list[dict[str, Any]], kind: str) -> str:
    names = join_names([r["issue"] for r in rows])
    plural = len(rows) > 1
    if kind == "switch":
        return names
    words = [year_word(fiw._original_tenor_years(r["issue"])) for r in rows]
    if all(words):
        stem = join_names([f"{w}-year" for w in words]) if plural else f"{words[0]}-year"
        return f"the {stem} treasury bond{'s' if plural else ''} {names}"
    return f"the treasury bond{'s' if plural else ''} {names}"


def _per_bond(rows, key, formatter):
    return [formatter(r.get(key)) for r in rows]


def build_notice(auction: dict[str, Any], cpi: Optional[dict[str, Any]], history: Optional[dict[str, Any]]) -> dict[str, Any]:
    kind = auction["kind"]
    day = date.fromisoformat(auction["value_date"])
    rows = [r for r in auction["rows"] if not r.get("error")]
    warnings: list[str] = []
    plural = len(rows) > 1
    names = [r["issue"] for r in rows]
    offered = auction.get("total_offered_kes_m")
    bids = sum(r["bids_kes_m"] for r in rows)
    accepted = sum(r["accepted_kes_m"] for r in rows)
    sub = bids / offered * 100
    acceptance = accepted / bids * 100
    reopened = all(r.get("years_to_maturity") is not None for r in rows)
    redemptions = auction.get("redemptions_kes_m") or 0.0
    new_borrowing = accepted - redemptions

    detail = []
    if reopened or kind == "switch":
        detail.append(f"{'tenors' if plural else 'a tenor'} to maturity of "
                      f"{join_names([f'{round_half_up(r['years_to_maturity'], 1):.1f} years' for r in rows])}"
                      f"{' respectively' if plural else ''}")
    detail.append(f"{'fixed coupon rates' if plural else 'a fixed coupon rate'} of "
                  f"{join_names([pct(r['coupon_pct']) for r in rows])}{' respectively' if plural else ''}")
    if kind == "switch":
        source = source_phrase(auction.get("source_securities"))
        if source is None:
            warnings.append("The switch results carry no readable source securities, so the opening sentence names the new bond only. "
                            "Add where the bonds were switched from.")
        lead = (f"the switch of treasury bonds from {source} to {join_names(names)}" if source
                else f"the switch of treasury bonds to {join_names(names)}")
    else:
        lead = _bond_phrase(rows, kind)
    p1 = (f"During the week, the Central Bank of Kenya released the auction results for {lead}, with {' and '.join(detail)}. "
          f"The bond{'s were' if plural else ' was'} {'oversubscribed' if sub > 100 else 'undersubscribed'}, with the overall "
          f"subscription rate coming in at {pct(sub)}, receiving bids worth Kshs {bn(bids)} bn against the offered Kshs {bn(offered)} bn.")

    yields = [pct(r["avg_rate_pct"]) for r in rows]
    everything = "all bids" if round(accepted, 6) == round(bids, 6) else "bids"
    p2 = f"The government accepted {everything} worth Kshs {bn(accepted)} bn, translating to an acceptance rate of {pct(acceptance)}. "
    if kind == "switch":
        competitive = sum(r["competitive_kes_m"] or 0 for r in rows)
        non = sum(r["noncompetitive_kes_m"] or 0 for r in rows)
        p2 += (f"Non-competitive bids accounted for {pct(non / accepted * 100)} of the accepted amount at Kshs {bn(non)} bn, with "
               f"competitive bids at Kshs {mn(competitive)} mn. ")
    p2 += (f"The weighted average yield for the accepted bids for the {join_names(names)} came in at "
           f"{join_names(yields)}{' respectively' if plural else ''}")
    if kind == "switch":
        clauses = []
        for r in rows:
            y, c = round_half_up(r["avg_rate_pct"], 1), round_half_up(r["coupon_pct"], 1)
            clauses.append("below" if y < c else "above" if y > c else "in line with")
        p2 += f", {join_names(clauses)} the {join_names([pct(r['coupon_pct']) for r in rows])} coupon{'s' if plural else ''}"
        priced = []
        for r in rows:
            price = r.get("price")
            if price is None:
                continue
            priced.append(f"at a {'premium' if price > 100 else 'discount'} of Kshs {round_half_up(price, 1):.1f} per Kshs 100"
                          if price != 100 else "at par")
        if priced and not plural:
            p2 += f", with the bond priced {priced[0]}"
    p2 += "."
    if reopened and kind != "switch":
        for r, y in zip(rows, yields):
            prev = fiw.last_reopening(history, r["issue"], auction["value_date"])
            if prev is None:
                continue
            now_v, was_v = round_half_up(r["avg_rate_pct"], 1), round_half_up(prev["rate"], 1)
            word = "higher than" if now_v > was_v else "lower than" if now_v < was_v else "the same as"
            p2 += (f" Notably, the {y} yield on {r['issue']} was {word} the {pct(prev['rate'])} recorded at its last "
                   f"reopening in {date.fromisoformat(prev['value_date']):%B %Y}.")

    paragraphs = [p1, p2]
    inflation_row, real_row = None, None
    if cpi is not None:
        month = date.fromisoformat(cpi["month"])
        rate = cpi["total"]["yy_pct"]
        reals = [r["avg_rate_pct"] - rate for r in rows]
        p3 = (f"With the inflation rate at {pct(rate)} as of {month:%B %Y}, the real return{'s' if plural else ''} of the "
              f"{join_names(names)} {'were' if kind == 'switch' and plural else 'was' if kind == 'switch' else 'are' if plural else 'is'} "
              f"{join_names([pct(x) for x in reals])}{' respectively' if plural else ''}.")
        tenors = [fiw._original_tenor_years(n) for n in names]
        if all(t is not None and t >= fiw.WHT_LONG_YEARS for t in tenors):
            taxed = [r["avg_rate_pct"] * (100 - fiw.WHT_LONG) / (100 - fiw.WHT_SHORT) for r in rows]
            tail = join_names([f"{pct(t)} for the {n}" for t, n in zip(taxed, names)])
            p3 += (f" Given the {pct(fiw.WHT_LONG)} withholding tax on the bonds, the tax equivalent yield{'s' if plural else ''} for "
                   f"shorter term bonds with {pct(fiw.WHT_SHORT)} withholding tax {'are' if plural else 'is'} {tail}.")
        paragraphs.append(p3)
        inflation_row = (f"Inflation ({month:%B %Y})", rate)
        real_row = reals
    else:
        warnings.append("KNBS's inflation rate could not be read, so the real return and tax equivalent yield are left out of the text and "
                        "the table. Add them by hand.")

    def blank_if_many(value, formatter):
        return [formatter(value)] * len(rows) if len(rows) == 1 else [""] * len(rows)

    grid: list[list[str]] = [[short_date(day), *names, "Totals"]]
    grid.append(["Due Date", *[due_date(r.get("due_date")) for r in rows], ""])
    grid.append(["Amount offered (Kshs Mn)", *blank_if_many(offered, mn), mn(offered)])
    grid.append(["Bids received (Kshs Mn)", *[mn(r["bids_kes_m"]) for r in rows], mn(bids)])
    grid.append(["Subscription rate (%)", *[pct(r["bids_kes_m"] / offered * 100) for r in rows], pct(sub)])
    grid.append(["Amount accepted", *[mn(r["accepted_kes_m"]) for r in rows], mn(accepted)])
    grid.append(["Acceptance rate (%)", *[pct(r["accepted_kes_m"] / r["bids_kes_m"] * 100) for r in rows], pct(acceptance)])
    grid.append(["Of which: Competitive Bids", *[mn(r["competitive_kes_m"]) for r in rows],
                 mn(sum(r["competitive_kes_m"] or 0 for r in rows))])
    grid.append(["Non-competitive bids", *[mn(r["noncompetitive_kes_m"]) for r in rows],
                 mn(sum(r["noncompetitive_kes_m"] or 0 for r in rows))])
    grid.append(["Rollover/Redemptions", *blank_if_many(redemptions, mn), mn(redemptions)])
    grid.append(["New Borrowing/(Net Repayment)", *blank_if_many(new_borrowing, mn), mn(new_borrowing)])
    grid.append(["Market weighted average rate", *_per_bond(rows, "market_rate_pct", pct), ""])
    grid.append(["Weighted average rate of accepted bids", *_per_bond(rows, "avg_rate_pct", pct), ""])
    grid.append(["Coupon Rate", *_per_bond(rows, "coupon_pct", pct), ""])
    grid.append(["Price", *[mn(r.get("price")) for r in rows], ""])
    if cpi is not None:
        grid.append([inflation_row[0], *[pct(inflation_row[1])] * len(rows), ""])
        grid.append(["Real Return", *[pct(x) for x in real_row], ""])
    for r in rows:
        if r.get("market_rate_pct") is None or r.get("price") is None or r.get("due_date") is None:
            warnings.append(f"{r['issue']}: a figure of the table (market rate, price or due date) is missing from CBK's results PDF.")
    return {"value_date": auction["value_date"], "kind": kind, "bonds": names, "paragraphs": paragraphs, "grid": grid,
            "warnings": warnings, "source_url": auction.get("url")}


def latest_cpi(fetchers: fiw.Fetchers, week: Any, problems: Optional[list[str]] = None) -> Optional[dict[str, Any]]:
    """KNBS's CPI release of the latest month out before the week, else the month before it, else None; why each month failed goes to ``problems``."""
    for month in fiw.cpi_months(week):
        try:
            got = fetchers.cpi(month)
        except Exception as exc:  # noqa: BLE001 - the month may not be out yet; the one before it is tried
            if problems is not None:
                problems.append(f"KNBS's CPI for {month:%B %Y} could not be read: {str(exc)[:400]}")
            continue
        if got and (got.get("total") or {}).get("yy_pct") is not None:
            return got
    return None


WINDOW_BEFORE, WINDOW_AFTER = 4, 7


def friday_before(value_date: date) -> date:
    """The Friday on or before a value date: the week whose auction settles on it."""
    return value_date - timedelta(days=(value_date.weekday() - 4) % 7)


def window_for(day: date) -> tuple[date, date]:
    """The value dates a check made on ``day`` looks at: from four days before it (a Monday auction can settle that Wednesday) to a week after."""
    return day - timedelta(days=WINDOW_BEFORE), day + timedelta(days=WINDOW_AFTER)


def build_notices(day: date, folder: Any, fetchers: Optional[fiw.Fetchers] = None, progress: Optional[Progress] = None) -> dict[str, Any]:
    fetchers = fetchers or fiw.Fetchers()
    progress = progress or Progress()
    start, end = window_for(day)
    warnings: list[str] = []
    with progress.step("Looking up CBK's T-bond results") as step:
        results = fetchers.tbonds(start, end)
        auctions = [a for a in results.get("auctions", []) if a.get("kind") in KINDS]
        step["detail"] = (f"{len(auctions)} auction(s) with a value date from {start.isoformat()} to {end.isoformat()}" if auctions
                          else f"none with a value date from {start.isoformat()} to {end.isoformat()} yet")
    for a in results.get("auctions", []):
        if a.get("kind") == "tap":
            warnings.append(f"The tap sale with value date {a['value_date']} has no notice here (only primary auctions and switches do).")
    notices = []
    for a in sorted(auctions, key=lambda x: x["value_date"]):
        if a.get("error") or not [r for r in a.get("rows", []) if not r.get("error")]:
            warnings.append(f"The results for value date {a['value_date']} could not be read: {a.get('error') or 'no bond row'}. Check {a.get('url')}.")
            progress.note(f"Reading the result of {a['value_date']}", "failed", a.get("error") or "no bond row")
            continue
        when = date.fromisoformat(a["value_date"])
        week = week_for(friday_before(when))
        with progress.step(f"KNBS inflation rate for the auction of {a['value_date']}") as step:
            cpi = latest_cpi(fetchers, week, warnings)
            step["detail"] = (f"{date.fromisoformat(cpi['month']):%B %Y}: {cpi['total']['yy_pct']}%" if cpi
                              else "not readable, the real return is left out")
            if cpi is None:
                step["status"] = "failed"
        history = None
        if all(r.get("years_to_maturity") is not None for r in a["rows"] if not r.get("error")):
            try:
                with progress.step(f"Earlier reopenings of the bond (for the Notably line)") as step:
                    history = fetchers.tbond_history(when - timedelta(days=fiw.TBOND_HISTORY_DAYS), when - timedelta(days=1), folder)
                    step["detail"] = f"{len((history or {}).get('auctions', []))} earlier auction(s) read"
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"Earlier reopenings could not be read ({exc}), so the 'Notably' line is left out for {a['value_date']}.")
        with progress.step(f"Drafting the notice for {a['value_date']}") as step:
            notices.append(build_notice(a, cpi, history))
            step["detail"] = ", ".join(notices[-1]["bonds"])
    if not notices:
        warnings.append(f"CBK has published no T-bond auction result with a value date from {start.isoformat()} to {end.isoformat()} yet.")
    return {"day": day.isoformat(), "notices": notices, "warnings": warnings}


def _run(paragraph, text, *, size, bold=False, underline=False, color=None):
    r = paragraph.add_run(text)
    r.font.name, r.font.size, r.bold, r.underline = FONT, Pt(size), bold or None, underline or None
    r._r.get_or_add_rPr().get_or_add_rFonts().set(qn("w:cs"), FONT)
    r._r.get_or_add_rPr().get_or_add_rFonts().set(qn("w:hAnsi"), FONT)
    if color:
        r.font.color.rgb = RGBColor.from_string(color)
    return r


def _set_cell(cell, text, *, fill, color, bold, centred, width_pct):
    tc_pr = cell._tc.get_or_add_tcPr()
    for old in list(tc_pr):
        tc_pr.remove(old)
    w = OxmlElement("w:tcW")
    w.set(qn("w:w"), str(width_pct))
    w.set(qn("w:type"), "pct")
    tc_pr.append(w)
    borders = OxmlElement("w:tcBorders")
    for side in ("top", "left", "bottom", "right"):
        b = OxmlElement(f"w:{side}")
        for k, v in (("val", "single"), ("sz", "4"), ("space", "0"), ("color", "auto")):
            b.set(qn(f"w:{k}"), v)
        borders.append(b)
    tc_pr.append(borders)
    if fill:
        shd = OxmlElement("w:shd")
        for k, v in (("val", "clear"), ("color", "auto"), ("fill", fill)):
            shd.set(qn(f"w:{k}"), v)
        tc_pr.append(shd)
    va = OxmlElement("w:vAlign")
    va.set(qn("w:val"), "center")
    tc_pr.append(va)
    para = cell.paragraphs[0]
    para.paragraph_format.space_after = Pt(0)
    para.paragraph_format.line_spacing = 1.0
    para.alignment = WD_ALIGN_PARAGRAPH.CENTER if centred else WD_ALIGN_PARAGRAPH.LEFT
    _run(para, text, size=9, bold=bold, color=color)


def _table(doc, grid, head_fill, note_fill, note_text, weights=None):
    cols = len(grid[0])
    if weights is None:
        first = 2541 if cols == 3 else 2100
        totals = 1029 if cols == 3 else 800
        middle = (5000 - first - totals) // (cols - 2)
        weights = [first, *[middle] * (cols - 2), totals]
    widths = [round(w * 5000 / sum(weights)) for w in weights]
    table = doc.add_table(rows=0, cols=cols)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl_pr = table._tbl.tblPr
    for old in list(tbl_pr):
        tbl_pr.remove(old)
    w = OxmlElement("w:tblW")
    w.set(qn("w:w"), "5000")
    w.set(qn("w:type"), "pct")
    tbl_pr.append(w)
    for col, width in zip(table._tbl.tblGrid.findall(qn("w:gridCol")), widths):
        col.set(qn("w:w"), str(round(width * 9016 / 5000)))
    highlighted = {"Amount accepted", "New Borrowing/(Net Repayment)", "Real Return"}
    for n, values in enumerate(grid):
        row = table.add_row()
        height = OxmlElement("w:trHeight")
        height.set(qn("w:val"), "285")
        row._tr.get_or_add_trPr().append(height)
        label = values[0]
        for c, text in enumerate(values):
            if n == 0:
                look = dict(fill=head_fill, color="FFFFFF", bold=True)
            elif label in highlighted:
                look = dict(fill=note_fill, color=note_text.get(label, "000000") if note_fill == YELLOW else "FFFFFF", bold=True)
            else:
                look = dict(fill=None, color="000000", bold=(label == "Due Date" and c < len(values) - 1) or (label == "" and n == 1))
            _set_cell(row.cells[c], text, centred=c > 0, width_pct=widths[c], **look)
    return table


def write_docx(notice: dict[str, Any]) -> bytes:
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(section, side, Cm(2.54))
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = FONT, Pt(10.5)
    normal.paragraph_format.space_after = Pt(8)
    heading = doc.add_paragraph()
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _run(heading, "T-Bond Auction Results", size=10.5, bold=True, underline=True)
    for text in notice["paragraphs"]:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        _run(p, text, size=10.5)
    grid = notice["grid"]
    _table(doc, grid, BLUE, BLUE, {})
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    _table(doc, grid, GREEN, YELLOW, {"Amount accepted": "FF0000", "New Borrowing/(Net Repayment)": "FF0000", "Real Return": "000000"})
    out = BytesIO()
    doc.save(out)
    return out.getvalue()


def filename(notice: dict[str, Any]) -> str:
    day = date.fromisoformat(notice["value_date"])
    return f"T-Bond results analysis {day:%d.%m.%y}.docx"
