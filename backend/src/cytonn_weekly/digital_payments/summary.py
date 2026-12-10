"""Word-doc summary of an approved Digital Payments review, for its recipients.

CLAUDE.md's process flow: after the analyst's accuracy pass and before publish,
The summary's recipients (insight only, not approvers) get a Word doc of the
analyst-checked values for their own awareness.  This module produces that file
and stops there; getting it to them (email, shared drive) is not built.

Only an APPROVED review produces a document.  A missing, in-progress or rejected
review raises SummaryNotAllowed, so a draft can never be mistaken for the checked
version.  The document carries the drafted section as the analyst approved it
(highlights, table, outlook) and none of the review mechanics: no flags,
resolutions or notes.

The section's stock-table rows are the raw fetcher rows, so they go through
format_table_rows() exactly as the review screen and the checker do, and the
figures read in the report's own format (372.7, (4.0%), 21.1x).  Highlight citation
links are rendered footnote-style: the anchor text gets a [n] marker and the URLs
are listed under the paragraph.

Typical usage
-------------
    path = write_latest_summary()          # latest saved review must be approved
    path = write_summary(review)           # or an approved CoordinatorReview you hold
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Optional, Union

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from cytonn_weekly.common.word_layout import keep_together, report_table
from cytonn_weekly.review import store as review_store
from cytonn_weekly.review.model import APPROVED, CoordinatorReview
from cytonn_weekly.digital_payments.fetcher import format_table_rows
from cytonn_weekly.drafting.results import LINK_RE
from cytonn_weekly.paths import DATA_DIR
from cytonn_weekly.report_types import WEEKLY

SUMMARY_DIR = DATA_DIR / "summaries"

TITLE = "Digital Payments: weekly insight summary"
TABLE_TITLE = "Digital Payments Stock Performance"
# Column order matches the published Cytonn report: Company, Year Open, prior price,
# current price, w/w change, YTD change, Forward P/E.  The two price columns carry
# the actual trading date in their header ("Price 20/11/2026") instead of a generic label.
TABLE_COLUMNS_STATIC = [
    ("company", "Company", False),
    ("ytd_open", "Year Open", True),
    ("prior_close", "Price 7 days ago", True),
    ("current_price", "Price", True),
    ("wow_pct", "w/w change", True),
    ("ytd_pct", "YTD change", True),
    ("forward_pe", "Forward P/E", True),
]


def table_columns(rows: list[dict[str, Any]] | None = None) -> list[tuple[str, str, bool]]:
    """Column spec with real dates in the price headers when rows are available."""
    if not rows:
        return TABLE_COLUMNS_STATIC
    current_dates = sorted({r["current_price_date"] for r in rows if r.get("current_price_date")})
    prior_dates = sorted({r["prior_close_date"] for r in rows if r.get("prior_close_date")})
    current_label = f"Price {_col_date(current_dates[-1])}" if current_dates else "Price"
    prior_label = f"Price {_col_date(prior_dates[-1])}" if prior_dates else "Price 7 days ago"
    return [
        ("company", "Company", False),
        ("ytd_open", "Year Open", True),
        ("prior_close", prior_label, True),
        ("current_price", current_label, True),
        ("wow_pct", "w/w change", True),
        ("ytd_pct", "YTD change", True),
        ("forward_pe", "Forward P/E", True),
    ]


def _col_date(iso: str) -> str:
    """Format an ISO date as dd/mm/yyyy for a column header."""
    d = datetime.fromisoformat(iso)
    return f"{d.day:02d}/{d.month:02d}/{d.year}"


# Keep TABLE_COLUMNS as an alias for backward compatibility (review screen, tests).
TABLE_COLUMNS = TABLE_COLUMNS_STATIC
_INK = RGBColor(0x1F, 0x2A, 0x44)
_GREY = RGBColor(0x59, 0x59, 0x59)
_RED = RGBColor(0xC0, 0x00, 0x00)


class SummaryNotAllowed(ValueError):
    """The review is missing or not approved, so no summary may be produced."""


# ---------------------------------------------------------------------------
# Guard
# ---------------------------------------------------------------------------

def require_weekly(review: CoordinatorReview) -> CoordinatorReview:
    """Return the review if it is a weekly one; SummaryNotAllowed for any other report type.

    The Word summary and its email are built from the weekly Digital Payments content
    (``items`` and ``outlook``).  A Markets Review or companion review has a different shape,
    so it is refused here, by name, rather than failing later on a missing key.
    """
    if review.report_type != WEEKLY:
        raise SummaryNotAllowed(
            f"review run {review.run_id} is a {review.report_type} review ({review.period or 'no period'}); "
            "the Word summary and its email exist for the weekly report only"
        )
    return review


def require_approved(review: Optional[CoordinatorReview]) -> CoordinatorReview:
    """Return the review if (and only if) it is a weekly review and approved; raise SummaryNotAllowed otherwise.

    Every summary and email function calls this first, so it is also where the weekly-only rule is enforced.
    """
    if review is None:
        raise SummaryNotAllowed("there is no saved review to summarize")
    require_weekly(review)
    if review.decision != APPROVED:
        state = review.decision or "still in progress"
        raise SummaryNotAllowed(f"review run {review.run_id} is {state}, not approved; no summary produced")
    if not review.is_approvable:  # a decision field alone is not proof; there must be a draft
        raise SummaryNotAllowed(f"review run {review.run_id} is marked approved but holds no draft")
    return review


# ---------------------------------------------------------------------------
# Content helpers
# ---------------------------------------------------------------------------

def footnote_links(body_md: str) -> tuple[str, list[tuple[int, str, str]]]:
    """Replace inline ``[anchor](url)`` links with ``anchor [n]``; return text and [(n, anchor, url)].

    One number per distinct URL, in order of first appearance.
    """
    numbers: dict[str, int] = {}
    sources: list[tuple[int, str, str]] = []

    def repl(m) -> str:
        anchor, url = m.group(1), m.group(2)
        if url not in numbers:
            numbers[url] = len(numbers) + 1
            sources.append((numbers[url], anchor, url))
        return f"{anchor} [{numbers[url]}]"

    return LINK_RE.sub(repl, body_md), sources


def _fmt_date(iso: str) -> str:
    d = datetime.fromisoformat(iso)
    return f"{d.day} {d:%b %Y}"


def _table_rows(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for it in items if it.get("kind") == "stock_table" for r in it.get("rows", [])]


def _average_row(stats: dict[str, Any], columns: list[tuple[str, str, bool]] | None = None) -> Optional[list[str]]:
    """The table's Average row, from the outlook stats (already checked against the table)."""
    if not any(k in stats for k in ("avg_wow_pct", "avg_ytd_pct", "avg_forward_pe")):
        return None
    shown = format_table_rows([{
        "company": "Average", "ticker": "", "current_price": None, "prior_close": None, "ytd_open": None,
        "wow_pct": stats.get("avg_wow_pct"), "ytd_pct": stats.get("avg_ytd_pct"),
        "forward_pe": stats.get("avg_forward_pe"),
    }])[0]
    cols = columns or TABLE_COLUMNS
    return [shown[k] if k in ("company", "wow_pct", "ytd_pct", "forward_pe") else "" for k, _, _ in cols]


# ---------------------------------------------------------------------------
# Document building
# ---------------------------------------------------------------------------

def _style_document(doc) -> None:
    for s in doc.sections:
        s.left_margin = s.right_margin = Inches(0.9)
        s.top_margin = s.bottom_margin = Inches(0.9)
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(11)
    normal.paragraph_format.space_after = Pt(6)
    heading = doc.styles["Heading 2"]
    heading.font.name, heading.font.size, heading.font.bold = "Calibri", Pt(12), True
    heading.font.color.rgb = _INK
    heading.paragraph_format.space_before, heading.paragraph_format.space_after = Pt(14), Pt(4)
    heading.paragraph_format.keep_with_next = True
    for style in (normal, heading):  # theme font attributes would override the font set above
        rfonts = style.element.rPr.rFonts
        rfonts.set(qn("w:eastAsia"), "Calibri")
        for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            rfonts.attrib.pop(qn(attr), None)


def _small(doc, text: str, *, color: RGBColor = _GREY, italic: bool = False, bold: bool = False):
    p = doc.add_paragraph()
    r = p.add_run(text)
    r.font.size, r.font.color.rgb, r.italic, r.bold = Pt(9), color, italic, bold
    p.paragraph_format.space_after = Pt(3)
    return p


def table_intro(rows: list[dict[str, Any]]) -> str:
    """The sentence under the table's heading, as the weekly issues print it (checked on #38 to #46 .2026)."""
    names = [r["company"] for r in rows]
    if not names:
        return ""
    covering = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return f"The table below presents a snapshot of US-listed digital payments stocks, covering {covering}:"


def year_open_label(sec: dict[str, Any]) -> str:
    return f"Year Open {str(sec['week_end'])[:4]}"


def add_outlook(doc, outlook: dict[str, Any]) -> None:
    """The closing paragraphs, one Word paragraph each, with no heading (the issues print none)."""
    text = outlook.get("text") or (outlook.get("text_md") or "").strip("*")
    for para in [t.strip() for t in text.split("\n\n") if t.strip()]:
        doc.add_paragraph(para)


def _add_table(doc, rows: list[dict[str, Any]], stats: dict[str, Any], year_open: Optional[str] = None) -> None:
    cols = table_columns(rows)
    if year_open:
        cols = [(k, year_open if k == "ytd_open" else label, num) for k, label, num in cols]
    shown = format_table_rows(rows)
    grid = [[label for _, label, _ in cols]] + [[r[k] for k, _, _ in cols] for r in shown]
    avg = _average_row(stats, cols)
    if avg:
        grid.append(avg)

    table = report_table(doc, grid, keep_last=True)   # the source line always follows
    widths = [1.55, 0.75, 0.9, 0.9, 0.7, 0.7, 0.75]
    for row in table.rows:
        for i, w in enumerate(widths):
            row.cells[i].width = Inches(w)

    lines = []
    failed = [f"{r['company']} ({r['ticker']})" for r in rows if r.get("error")]
    if failed:
        lines.append(_small(doc, f"Price data could not be retrieved for: {', '.join(failed)}.", italic=True))
    if "advancers" in stats and "decliners" in stats:
        lines.append(_small(doc, f"Week over week: {stats['advancers']} advancers, {stats['decliners']} decliners."))
    dates = sorted({r["current_price_date"] for r in rows if r.get("current_price_date")})
    asof = f", prices as of {_fmt_date(dates[-1])}" if dates else ""
    lines.append(_small(doc, f"Source: Yahoo Finance{asof}. Forward P/E is based on analyst consensus forward earnings estimates."))
    keep_together(lines)


def build_summary_document(review: CoordinatorReview):
    """The python-docx Document for an approved review (raises SummaryNotAllowed otherwise)."""
    require_approved(review)
    sec = review.section
    doc = Document()
    _style_document(doc)
    doc.core_properties.title = TITLE
    doc.core_properties.author = "Cytonn Weekly tool"

    drafted_by = {i.get("drafted_by") for i in sec["items"] if i.get("kind") == "highlight"}
    drafted_by.add(sec["outlook"].get("drafted_by"))
    if any(str(d).startswith("local:") for d in drafted_by):
        p = doc.add_paragraph()
        r = p.add_run("DEV MODE DRAFT (local model): NOT FOR CIRCULATION")
        r.bold, r.font.color.rgb = True, _RED

    p = doc.add_paragraph()
    r = p.add_run(TITLE)
    r.bold, r.font.size, r.font.color.rgb = True, Pt(20), _INK
    p.paragraph_format.space_after = Pt(2)
    _small(doc, f"Report week {_fmt_date(sec['week_start'])} to {_fmt_date(sec['week_end'])}", bold=True)
    _small(doc, f"Checked and approved by the analyst on {_fmt_date(review.decided_at)}. "
                "For your awareness ahead of publication.")

    found = sum(1 for it in sec["items"] if it.get("kind") == "highlight")
    if sec.get("shortfall"):
        _small(doc, f"Only {found} of {found + sec['shortfall']} highlights were found this week.",
               color=_RED, italic=True)

    for it in sec["items"]:
        if it["kind"] == "highlight":
            doc.add_heading(it["headline"], level=2)
            text, sources = footnote_links(it.get("body_md") or it["body"])
            doc.add_paragraph(text)
            if sources:
                p = _small(doc, "Sources:")
                for n, anchor, url in sources:
                    p.add_run().add_break()
                    r = p.add_run(f"[{n}] {anchor}: {url}")
                    r.font.size, r.font.color.rgb = Pt(9), _GREY
        elif it["kind"] == "stock_table":
            doc.add_heading(TABLE_TITLE, level=2)
            if table_intro(it["rows"]):
                doc.add_paragraph(table_intro(it["rows"]))
            _add_table(doc, it["rows"], sec["outlook"].get("stats") or {}, year_open_label(sec))

    add_outlook(doc, sec["outlook"])
    return doc


def build_draft_document(review: CoordinatorReview):
    """The Document for a weekly Digital Payments draft, laid out as #45.2026 prints the section.

    Unlike the approved summary it needs no approval: it is the analyst's own working copy, marked as a draft.
    Dev-mode drafts are refused. Raises SummaryNotAllowed otherwise only for a non-weekly or empty review.
    """
    require_weekly(review)
    if not review.is_approvable:
        raise SummaryNotAllowed(f"review run {review.run_id} holds no draft")
    sec = review.section
    drafted_by = {i.get("drafted_by") for i in sec["items"] if i.get("kind") == "highlight"}
    drafted_by.add(sec["outlook"].get("drafted_by"))
    if any(str(d).startswith("local:") for d in drafted_by):
        raise SummaryNotAllowed(f"review run {review.run_id} was drafted by the local dev-mode model")

    doc = Document()
    _style_document(doc)
    doc.core_properties.title = "Digital Payments Weekly Highlights (draft)"
    doc.core_properties.author = "Cytonn Weekly tool"

    p = doc.add_paragraph()
    r = p.add_run("Digital Payments Weekly Highlights")
    r.bold, r.font.size, r.font.color.rgb = True, Pt(20), _INK
    p.paragraph_format.space_after = Pt(2)
    _small(doc, f"Report week {_fmt_date(sec['week_start'])} to {_fmt_date(sec['week_end'])}", bold=True)
    _small(doc, "DRAFT: not yet reviewed or approved by the analyst. Check every figure and link before using it.",
           color=_RED, bold=True)

    for it in sec["items"]:
        if it["kind"] == "highlight":
            doc.add_heading(it["headline"], level=2)
            text, sources = footnote_links(it.get("body_md") or it["body"])
            doc.add_paragraph(text)
            if sources:
                p = _small(doc, "Sources:")
                for n, anchor, url in sources:
                    p.add_run().add_break()
                    r = p.add_run(f"[{n}] {anchor}: {url}")
                    r.font.size, r.font.color.rgb = Pt(9), _GREY
        elif it["kind"] == "stock_table":
            rows = it["rows"]
            doc.add_heading(TABLE_TITLE, level=2)
            if table_intro(rows):
                doc.add_paragraph(table_intro(rows))
            _add_table(doc, rows, sec["outlook"].get("stats") or {}, year_open_label(sec))

    add_outlook(doc, sec["outlook"])
    return doc


def write_draft(review: CoordinatorReview, out_dir: Optional[Union[Path, str]] = None) -> Path:
    """Write the draft .docx for ``review`` (any decision state) and return its path."""
    doc = build_draft_document(review)
    folder = Path(out_dir) if out_dir is not None else SUMMARY_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"digital_payments_draft_{review.section['week_end']}_run{review.run_id}.docx"
    doc.save(path)
    return path


# ---------------------------------------------------------------------------
# Writing the file
# ---------------------------------------------------------------------------

def default_summary_path(review: CoordinatorReview) -> Path:
    return SUMMARY_DIR / f"digital_payments_summary_{review.section['week_end']}_run{review.run_id}.docx"


def write_summary(review: Optional[CoordinatorReview], out_path: Optional[Union[Path, str]] = None) -> Path:
    """Write the .docx for an approved review and return its path.

    Raises SummaryNotAllowed (writing nothing) if ``review`` is None, undecided,
    rejected or not truly approved.  ``out_path`` defaults to
    data/summaries/digital_payments_summary_<week end>_run<id>.docx; an existing file
    at the path is replaced.
    """
    doc = build_summary_document(review)  # raises SummaryNotAllowed before anything is written
    path = Path(out_path) if out_path is not None else default_summary_path(review)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return path


def write_latest_summary(
    out_path: Optional[Union[Path, str]] = None,
    *,
    section: str = review_store.SECTION,
    report_type: str = WEEKLY,
    db_path: Optional[Union[Path, str]] = None,
) -> Path:
    """Summarize the latest saved review for ``section``, which must be an approved weekly review.

    ``report_type`` exists only so the weekly-only rule can be seen to hold: anything but
    weekly is refused (SummaryNotAllowed), never summarized.

    Deliberately the latest, not the latest approved one: if a newer draft exists
    that is still in progress or was rejected, this raises rather than quietly
    summarizing an older week.
    """
    return write_summary(review_store.load_latest_review(section, report_type=report_type, db_path=db_path), out_path)
