from __future__ import annotations

from datetime import date, timedelta
from io import BytesIO
from typing import Any, Optional

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.shared import Cm, Pt

from cytonn_weekly.common.formatting import round_half_up
from cytonn_weekly.fixed_income import tbond_notice as tn
from cytonn_weekly.fixed_income import weekly as fiw
from cytonn_weekly.fixed_income.notice_progress import Progress
from cytonn_weekly.weekly.prose import join_names, ordinal_word
from cytonn_weekly.weekly.week import week_for

WEIGHTS = [2000, 900, 780, 850, 760]
RED_ROWS = {"Amount accepted": "FF0000", "New Borrowing/(Net Repayment)": "FF0000", "Real Return": "000000"}


def mn_signed(value: float) -> str:
    return f"({tn.mn(-value)})" if round_half_up(value, 1) < 0 else tn.mn(value)


def pct2(value: float) -> str:
    return f"{round_half_up(value, 2):.2f}%"


def bn2(value_mn: float) -> str:
    return f"{round_half_up(value_mn / 1000, 2):,.2f}"


def _sub(row: dict[str, Any]) -> float:
    return row["bids_kes_m"] / row["offered_kes_m"] * 100


def _direction(change: float, up: str, down: str, same: str) -> str:
    return up if change > 0 else down if change < 0 else same


def _yield_parts(row: dict[str, Any]) -> dict[str, Any]:
    change = (row["avg_rate_pct"] - row["prior_avg_rate_pct"]) * 100
    bps = round_half_up(abs(change), 1)
    return {"tenor": row["tenor"], "change": 0.0 if bps == 0 else change, "bps": f"{bps:.1f} bps",
            "now": pct2(row["avg_rate_pct"]), "was": pct2(row["prior_avg_rate_pct"])}


def yields_paragraph(rows: list[dict[str, Any]]) -> str:
    parts = [_yield_parts(r) for r in rows]
    signs = [(p["change"] > 0) - (p["change"] < 0) for p in parts]
    if 0 in signs:
        clauses = [f"the yield on the {p['tenor']} paper "
                   + (f"was unchanged at {p['now']}" if p["change"] == 0 else
                      f"{_direction(p['change'], 'increased', 'decreased', '')} by {p['bps']} to {p['now']} from {p['was']} "
                      f"recorded the previous week") for p in parts]
        return f"The yields on the government papers showed a mixed performance, with {'; '.join(clauses)}."
    if len(set(signs)) == 1:
        up = signs[0] > 0
        first, r1, r2 = sorted(parts, key=lambda x: -abs(x["change"]))
        return (f"The yields on the government papers {'increased' if up else 'declined'}, with the yield on the "
                f"{first['tenor']} paper {'increasing' if up else 'decreasing'} the most by {first['bps']} to {first['now']} "
                f"from {first['was']} recorded the previous week, while the yields on the {r1['tenor']} and {r2['tenor']} "
                f"papers {'increased' if up else 'decreased'} by {r1['bps']} and {r2['bps']} to {r1['now']} and {r2['now']}, "
                f"respectively, from {r1['was']} and {r2['was']} recorded the previous week.")
    lone_sign = next(s for s in signs if signs.count(s) == 1)
    lone = parts[signs.index(lone_sign)]
    a, b = sorted((p for p in parts if p is not lone), key=lambda x: -abs(x["change"]))
    ing = _direction(lone["change"], "increasing", "decreasing", "")
    tail = (f"remain relatively unchanged at {lone['now']}" if lone["now"] == lone["was"]
            else f"{lone['now']} from {lone['was']} recorded the previous week")
    verb = _direction(a["change"], "increased", "decreased", "")
    return (f"The yields on the government papers showed a mixed performance, with the yield on the {lone['tenor']} paper "
            f"{ing} by {lone['bps']} to {tail}. The yields on the {a['tenor']} paper however, {verb} the most by {a['bps']} to "
            f"{a['now']} from {a['was']} recorded the previous week, while the yields on the {b['tenor']} paper {verb} by "
            f"{b['bps']} to {b['now']} from {b['was']} recorded the previous week.")


def build_notice(auction: dict[str, Any], previous: dict[str, Any], cpi: Optional[dict[str, Any]], streak: Optional[int],
                 streak_warning: Optional[str] = None) -> dict[str, Any]:
    rows, prev = auction["rows"], previous["rows"]
    warnings = [streak_warning] if streak_warning else []
    sub = sum(r["bids_kes_m"] for r in rows) / sum(r["offered_kes_m"] for r in rows) * 100
    psub = sum(r["bids_kes_m"] for r in prev) / sum(r["offered_kes_m"] for r in prev) * 100
    run = f" for the {ordinal_word(streak)} consecutive week" if sub > 100 and streak and streak > 1 else ""
    delta = round_half_up(sub, 1) - round_half_up(psub, 1)
    p1 = (f"This week, T-bills were {'oversubscribed' if sub > 100 else 'undersubscribed'}{run}, with the overall subscription "
          f"rate coming in at {tn.pct(sub)}, {_direction(delta, 'higher than', 'lower than', 'unchanged from')} the subscription "
          f"rate of {tn.pct(psub)} recorded the previous week.")
    by = {r["tenor"]: r for r in rows}
    pby = {r["tenor"]: r for r in prev}
    s = {t: _sub(by[t]) for t in by}
    ps = {t: _sub(pby[t]) for t in pby}
    d = {t: round_half_up(s[t], 1) - round_half_up(ps[t], 1) for t in s}
    shortest_now = s["91-day"] >= max(s["182-day"], s["364-day"])
    shortest_then = ps["91-day"] >= max(ps["182-day"], ps["364-day"])
    lead = ("Investors' preference for the shorter 91-day paper persisted, with the paper receiving"
            if shortest_now and shortest_then else "The 91-day paper received")
    p2 = (f"{lead} bids worth Kshs {tn.bn(by['91-day']['bids_kes_m'])} bn against the offered Kshs {tn.bn(by['91-day']['offered_kes_m'])} bn, "
          f"translating to a subscription rate of {tn.pct(s['91-day'])}, {_direction(d['91-day'], 'higher than', 'lower than', 'unchanged from')} "
          f"the subscription rate of {tn.pct(ps['91-day'])} recorded the previous week.")
    if d["182-day"] and d["364-day"] and (d["182-day"] > 0) == (d["364-day"] > 0):
        p3 = (f"The subscription rates for the 182-day and 364-day papers {_direction(d['182-day'], 'increased', 'decreased', '')} to "
              f"{tn.pct(s['182-day'])} and {tn.pct(s['364-day'])}, from {tn.pct(ps['182-day'])} and {tn.pct(ps['364-day'])}, "
              f"recorded the previous week, respectively.")
    else:
        p3 = (f"The subscription rate for the 182-day paper {_direction(d['182-day'], 'increased', 'decreased', 'was unchanged')} to "
              f"{tn.pct(s['182-day'])} from {tn.pct(ps['182-day'])} recorded the previous week, while that of the 364-day paper "
              f"{_direction(d['364-day'], 'increased', 'decreased', 'was unchanged')} to {tn.pct(s['364-day'])} from "
              f"{tn.pct(ps['364-day'])} recorded the previous week.")
    accepted = sum(r["accepted_kes_m"] for r in rows)
    bids = sum(r["bids_kes_m"] for r in rows)
    p4 = (f"The government accepted a total of Kshs {bn2(accepted)} bn worth of bids out of Kshs {bn2(bids)} bn bids received, "
          f"translating to an acceptance rate of {pct2(accepted / bids * 100)}.")
    paragraphs = [p1, p2, p3, p4, yields_paragraph(rows)]

    redemptions = [r.get("redemptions_kes_m") or 0.0 for r in rows]
    borrowing = [r["accepted_kes_m"] - x for r, x in zip(rows, redemptions)]
    day = date.fromisoformat(auction["value_date"])
    grid: list[list[str]] = [[tn.short_date(day), *[r["tenor"] for r in rows], "Totals"],
                             ["", *[tn.due_date(r.get("due_date")) for r in rows], ""]]
    offered = sum(r["offered_kes_m"] for r in rows)
    grid += [
        ["Amount offered (Kshs Mn)", *[tn.mn(r["offered_kes_m"]) for r in rows], tn.mn(offered)],
        ["Bids received (Kshs Mn)", *[tn.mn(r["bids_kes_m"]) for r in rows], tn.mn(bids)],
        ["Subscription rate (%)", *[tn.pct(_sub(r)) for r in rows], tn.pct(sub)],
        ["Amount accepted", *[tn.mn(r["accepted_kes_m"]) for r in rows], tn.mn(accepted)],
        ["Acceptance rate (%)", *[tn.pct(r["accepted_kes_m"] / r["bids_kes_m"] * 100) for r in rows], pct2(accepted / bids * 100)],
        ["Of which: Competitive Bids", *[tn.mn(r["competitive_kes_m"]) for r in rows], tn.mn(sum(r["competitive_kes_m"] or 0 for r in rows))],
        ["Non-competitive bids", *[tn.mn(r["noncompetitive_kes_m"]) for r in rows], tn.mn(sum(r["noncompetitive_kes_m"] or 0 for r in rows))],
        ["Rollover/Redemptions", *[tn.mn(x) for x in redemptions], tn.mn(sum(redemptions))],
        ["New Borrowing/(Net Repayment)", *[mn_signed(x) for x in borrowing], mn_signed(sum(borrowing))],
        ["Market weighted average rate", *[pct2(r["market_rate_pct"]) for r in rows], ""],
        ["Weighted Average rate of accepted bids", *[pct2(r["avg_rate_pct"]) for r in rows], ""],
        ["Previous Market weighted average rate", *[pct2(pby[r["tenor"]]["market_rate_pct"]) for r in rows], ""],
        ["Previous Weighted Average rate of accepted bids", *[pct2(r["prior_avg_rate_pct"]) for r in rows], ""],
    ]
    if cpi is not None:
        month = date.fromisoformat(cpi["month"])
        rate = cpi["total"]["yy_pct"]
        grid.append([f"Inflation ({month:%B %Y})", *[tn.pct(rate)] * len(rows), ""])
        grid.append(["Real Return", *[tn.pct(r["avg_rate_pct"] - rate) for r in rows], ""])
    else:
        warnings.append("KNBS's inflation rate could not be read, so the inflation and real return rows are left out. Add them by hand.")
    for r in rows:
        if r.get("market_rate_pct") is None or r.get("due_date") is None:
            warnings.append(f"{r['tenor']}: the market rate or due date is missing from CBK's results PDF.")
    return {"value_date": auction["value_date"], "kind": "tbill", "bonds": [r["tenor"] for r in rows], "paragraphs": paragraphs,
            "grid": grid, "warnings": warnings, "source_url": auction.get("url")}


def _usable(auction: Optional[dict[str, Any]]) -> bool:
    return bool(auction) and not auction.get("error") and len(auction.get("rows") or []) == len(fiw.TENORS) and all(
        not r.get("error") and r.get("offered_kes_m") and r.get("bids_kes_m") is not None and r.get("accepted_kes_m") is not None
        and r.get("avg_rate_pct") is not None and r.get("prior_avg_rate_pct") is not None for r in auction["rows"])


def build_notices(day: date, folder: Any, fetchers: Optional[fiw.Fetchers] = None, progress: Optional[Progress] = None) -> dict[str, Any]:
    fetchers = fetchers or fiw.Fetchers()
    progress = progress or Progress()
    start, end = tn.window_for(day)
    with progress.step("Looking up CBK's T-bill results") as step:
        fetched = fetchers.tbill_results(start - timedelta(days=21), end, folder)
        auctions = sorted((a for a in fetched.get("auctions", [])), key=lambda a: a["value_date"], reverse=True)
        inside = [a for a in auctions if start <= date.fromisoformat(a["value_date"]) <= end]
        step["detail"] = (f"auction of {inside[0]['value_date']} found" if inside
                          else f"none with a value date from {start.isoformat()} to {end.isoformat()} yet")
    if not inside:
        return {"day": day.isoformat(), "notices": [],
                "warnings": [f"CBK has published no T-bill auction result with a value date from {start.isoformat()} to {end.isoformat()} yet."]}
    current = inside[0]
    older = [a for a in auctions if a["value_date"] < current["value_date"]]
    previous = older[0] if older else None
    if not _usable(current) or not _usable(previous):
        bad = current if not _usable(current) else (previous or {})
        which = "this" if not _usable(current) else "the previous"
        progress.note("Reading the results", "failed", bad.get("error") or "a tenor or figure is missing")
        return {"day": day.isoformat(), "notices": [],
                "warnings": [f"The {which} T-bill result could not be read in full ({bad.get('error') or 'a tenor or figure is missing'}), "
                             f"so no notice is drafted. Check {bad.get('url') or 'the CBK results page'}."]}
    warnings: list[str] = []
    week = week_for(tn.friday_before(date.fromisoformat(current["value_date"])))
    streak, streak_warning = None, None
    if sum(r["bids_kes_m"] for r in current["rows"]) > sum(r["offered_kes_m"] for r in current["rows"]):
        try:
            with progress.step("Counting consecutive oversubscribed weeks (reads up to a year of CBK results)") as step:
                history = fetchers.tbill_streak(week.value_date_window[0] - timedelta(weeks=fiw.STREAK_LOOKBACK_WEEKS),
                                                week.value_date_window[1], folder)
                streak, how = fiw.oversubscribed_weeks(history, week)
                step["detail"] = f"{streak} week(s)" if streak is not None else f"left out: {how}"
                if streak is None:
                    streak_warning = f"The number of consecutive oversubscribed weeks is left out ({how})."
                    step["status"] = "failed"
        except Exception as exc:  # noqa: BLE001
            streak_warning = f"The number of consecutive oversubscribed weeks is left out (earlier results could not be read: {exc})."
    with progress.step("KNBS inflation rate") as step:
        cpi = tn.latest_cpi(fetchers, week, warnings)
        step["detail"] = f"{date.fromisoformat(cpi['month']):%B %Y}: {cpi['total']['yy_pct']}%" if cpi else "not readable, the real return is left out"
        if cpi is None:
            step["status"] = "failed"
    with progress.step(f"Drafting the notice for {current['value_date']}"):
        notice = build_notice(current, previous, cpi, streak, streak_warning)
    return {"day": day.isoformat(), "notices": [notice], "warnings": warnings}


def write_docx(notice: dict[str, Any]) -> bytes:
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(section, side, Cm(2.54))
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = tn.FONT, Pt(10.5)
    normal.paragraph_format.space_after = Pt(8)
    heading = doc.add_paragraph()
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
    tn._run(heading, "T-bill Performance", size=10.5, bold=True, underline=True)
    for text in notice["paragraphs"]:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        tn._run(p, text, size=10.5)
    tn._table(doc, notice["grid"], tn.BLUE, tn.BLUE, {}, WEIGHTS)
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    tn._table(doc, notice["grid"], tn.GREEN, tn.YELLOW, RED_ROWS, WEIGHTS)
    out = BytesIO()
    doc.save(out)
    return out.getvalue()


def filename(notice: dict[str, Any]) -> str:
    return f"Tbill performance {date.fromisoformat(notice['value_date']):%d.%m.%Y}.docx"
