"""The weekly report as one Word file, in the real issue's order, or one section of it as its own file.

Every section whose draft is finished is exported, approved or not (``exportable``); a section not started, still
drafting, failed or holding only placeholders is left out, and the file says nothing about it.  Approval no longer
gates the file, but the file claims approval only when every section in it is approved.  The file is for whoever
lays the issue out and loads it into the CMS; nothing here sends or publishes it (publishing to the CMS is still a
blocked stub, and ``refuse_to_send`` still blocks a dev-mode draft).

What it holds, read from Cytonn Weekly #38.2026 (cytonnreport.com issue 891):

* the five sections under the issue's own headings, in its order;
* every table as a Word table, with its source line and footnotes;
* each chart the real issue carries, where the issue puts it: the tool's own picture (6.0 in wide, with a line under it
  saying it is from the analyst workbook and not verified) for a chart it drew and the analyst approved, otherwise
  "[Chart to add: <caption>]" for the team's own chart (``_chart`` says each case);
* text carried forward from the previous issue marked as such, so it cannot pass for finished copy; a part that was
  not drafted (an ``unavailable`` block) is left out entirely, with no line, heading or gap in the numbering, and is
  listed on the review screen only;
* "Executive Summary:" on page 1, after the title, as the published issue (#41.2026) prints it: each section's summary
  as one paragraph led by the section's name in bold, a section with no summary left out.

A dev-mode draft (any piece drafted by the local model) is exported with a DEV MODE
watermark and banner on every page, and ``refuse_to_send`` blocks any path that would send
it, by the same test the Word summary's email path uses.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any, Optional, Union

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import parse_xml
from docx.shared import Inches, Pt, RGBColor

from cytonn_weekly import paths
from cytonn_weekly.charts import store as chart_store
from cytonn_weekly.charts.block import PROVENANCE, team_chart_chosen
from cytonn_weekly.common.plain_style import house_numbers, report_text, scrub_dashes
from cytonn_weekly.common.word_layout import (
    add_report_text,
    apply_report_look,
    executive_summary,
    keep_together,
    report_table,
    small_line,
    title,
    title_line,
)
from cytonn_weekly.review import store as review_store
from cytonn_weekly.review.model import APPROVED, CoordinatorReview
from cytonn_weekly.digital_payments.delivery import DevModeDeliveryBlocked, is_dev_mode_review
from cytonn_weekly.digital_payments.fetcher import format_table_rows
from cytonn_weekly.digital_payments.summary import (
    table_columns,
    TABLE_TITLE,
    SOURCE_LINE,
    table_intro,
    year_open_label,
    _average_row,
    _style_document,
)
from cytonn_weekly.real_estate.review_run import layout as real_estate_layout
from cytonn_weekly.report_sections import SECTIONS, SectionSpec, is_current, latest_runs, report_periods
from cytonn_weekly.report_types import WEEKLY, week_ending_of
from cytonn_weekly.weekly import chart_uploads
from cytonn_weekly.weekly.summaries import section_summary
from cytonn_weekly.weekly.week import Week, day_text, latest_friday, ordinal, week_for

DEV_LABEL = "DEV MODE DRAFT (local model): NOT FOR PUBLICATION OR CIRCULATION"
WATERMARK = "DEV MODE DRAFT"
SUMMARY_HEADING = "Executive Summary:"
GUIDE_LINE = "Focus of the Week: analyst to write"
CARRIED_NOTE = "[Carried forward from the previous issue: edit before publishing]"
SUGGESTED_NOTE = "[Suggested by the tool: edit before publishing]"
CHART_WIDTH = Inches(6.0)
CHART_NOT_VERIFIED = f"{PROVENANCE[0].upper()}{PROVENANCE[1:]}."   # its own paragraph, so the editor can delete it
PICTURE_UNVERIFIED = "[Chart not drawn: the stored picture could not be verified]"
UPLOAD_UNREADABLE = "[Chart image not used: the uploaded picture could not be read. Upload it again.]"

UNLABELLED_CARRIED = ("outlook", "shilling_pressure")   # carried blocks the export prints with no heading

# The issue's own section headings (#38.2026).
HEADINGS = {"fixed_income": "Fixed Income", "equities": "Equities",
            "real_estate": "Real Estate", "digital_payments": "Digital Payments Weekly Highlights", "focus": "Focus of the Week"}

_RED = RGBColor(0xC0, 0x00, 0x00)
_INK = RGBColor(0x1F, 0x2A, 0x44)


class ExportNotAllowed(ValueError):
    """The weekly report cannot be exported yet; the message names each section that is not approved."""


# ---------------------------------------------------------------------------
# Which reviews make the week's report
# ---------------------------------------------------------------------------

def weekly_reviews(db_path: Optional[Union[Path, str]], period: str, today: Optional[date] = None
                   ) -> list[tuple[SectionSpec, Optional[CoordinatorReview]]]:
    """Each weekly section with its newest review of this period, or None if it has none (or an old unlabelled one)."""
    runs = latest_runs(db_path, WEEKLY, period)
    out = []
    for spec in SECTIONS:
        run = runs.get(spec.slug)
        review = None
        if run is not None and is_current(WEEKLY, period, run["run_date"], today):
            review = review_store.load_review(run["run_id"], db_path=db_path)
        out.append((spec, review))
    return out


def _state(review: Optional[CoordinatorReview]) -> str:
    if review is None:
        return "not_drafted"
    return review.decision or "in_review"


NONE_FINISHED = "No section has a finished draft for this week yet. Draft a section, then export."


def is_placeholder(review: CoordinatorReview) -> bool:
    """A review with nothing but placeholders: every block is ``unavailable`` (or there are none), or a Digital
    Payments review with no items."""
    section = review.section
    if "blocks" in section:
        return all(b.get("kind") == "unavailable" for b in section["blocks"])
    return not section.get("items")


def left_out_reason(review: Optional[CoordinatorReview], live: Optional[str]) -> Optional[str]:
    """Why a section is left out of the export, or None when its draft is finished.  ``live`` is the API's newest run
    state of the section ("drafting" or "failed"), which wins over an older saved review; approval plays no part."""
    if live == "drafting":
        return "still drafting"
    if live == "failed":
        return "failed"
    if review is None:
        return "not started"
    return "placeholder only" if is_placeholder(review) else None


def exportable(reviews: list[tuple[SectionSpec, Optional[CoordinatorReview]]], live: Optional[dict[str, str]] = None
               ) -> tuple[list[tuple[SectionSpec, CoordinatorReview]], list[str]]:
    """The sections with a finished draft, in the report's order, and "<title> (<reason>)" for each one left out."""
    live = live or {}
    kept, out = [], []
    for spec, review in reviews:
        why = left_out_reason(review, live.get(spec.slug))
        if why:
            out.append(f"{spec.title} ({why})")
        else:
            kept.append((spec, review))
    return kept, out


def export_status(db_path: Optional[Union[Path, str]], period: str, today: Optional[date] = None,
                  inputs_root: Optional[Union[Path, str]] = None, live: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """Whether the week's report can be exported (any section's draft finished), each section's state, what the export
    leaves out and why, and how many chart slots have no image."""
    reviews = weekly_reviews(db_path, period, today)
    live = live or {}
    sections = [{"slug": spec.slug, "title": HEADINGS.get(spec.slug, spec.title), "state": _state(review),
                 "run_id": review.run_id if review else None,
                 "left_out_reason": left_out_reason(review, live.get(spec.slug)),
                 "file_name": section_file_name(spec, period, reviews, today),
                 "flagged_accepted_on_approval": review.accepted_on_approval() if review and review.decision == APPROVED else 0}
                for spec, review in reviews]
    kept, left_out = exportable(reviews, live)
    dev = [HEADINGS.get(spec.slug, spec.title) for spec, review in kept if is_dev_mode_review(review)]
    return {"period": period, "ready": bool(kept), "reason": None if kept else NONE_FINISHED,
            "all_approved": all(s["state"] == APPROVED for s in sections), "left_out": left_out, "sections": sections,
            "is_dev_draft": bool(dev), "dev_sections": dev, "dev_mode_label": DEV_LABEL if dev else None,
            "can_send": not dev, "file_name": file_name(period, focus_title(kept, typed_first=True)),
            "charts_missing": chart_uploads.missing(export_week(period, reviews, today), inputs_root)}


def week_choices(db_path: Optional[Union[Path, str]], today: Optional[date] = None) -> list[dict[str, Any]]:
    """The weeks an analyst can choose to draft, newest first: the coming Friday and the last eight, each with how many
    of the five sections' newest runs (the export's grouping) are approved and a status: not_started, in_progress or approved."""
    friday = latest_friday(today or date.today())
    out = []
    for n in range(1, -8, -1):
        ending = friday + timedelta(days=7 * n)
        period = f"Week ending {ending.isoformat()}"
        runs = latest_runs(db_path, WEEKLY, period)
        approved = sum(1 for spec in SECTIONS if runs.get(spec.slug, {}).get("decision") == APPROVED)
        status = "approved" if approved == len(SECTIONS) else "in_progress" if runs else "not_started"
        out.append({"week_ending": ending.isoformat(), "period": period, "status": status,
                    "approved": approved, "total": len(SECTIONS)})
    return out


def approved_weeks(db_path: Optional[Union[Path, str]], today: Optional[date] = None) -> dict[str, Any]:
    """Every weekly period whose five sections' newest runs are all approved, newest week first, and the week after
    the latest of them (``next_week_ending``, None when no week is fully approved). ``default_week_ending``, never
    None, is the latest Friday: approvals never move it, the analyst chooses the week (``choices``, see
    ``week_choices``).

    A week is a period label, grouped exactly as the export groups it (``weekly_reviews``); its week ending is the
    one the export's chart uploads read (``export_week``)."""
    weeks = []
    for period in report_periods(db_path, WEEKLY):
        reviews = weekly_reviews(db_path, period, today)
        if any(_state(review) != APPROVED for _, review in reviews):
            continue
        weeks.append({
            "period": period, "week_ending": export_week(period, reviews, today).ending.isoformat(),
            "approved_at": max(review.decided_at or "" for _, review in reviews),
            "is_dev_draft": any(is_dev_mode_review(review) for _, review in reviews),
            "can_export": True,   # the export refuses only a week that is not fully approved
            "sections": [{"slug": spec.slug, "title": HEADINGS.get(spec.slug, spec.title), "run_id": review.run_id}
                         for spec, review in reviews],
        })
    weeks.sort(key=lambda w: (w["week_ending"], w["approved_at"]), reverse=True)
    latest = date.fromisoformat(weeks[0]["week_ending"]) if weeks else None
    after = latest + timedelta(days=7) if latest else None
    return {"weeks": weeks, "next_week_ending": after.isoformat() if after else None,
            "default_week_ending": latest_friday(today or date.today()).isoformat(),
            "choices": week_choices(db_path, today)}


def refuse_to_send(reviews: list[tuple[SectionSpec, CoordinatorReview]]) -> None:
    """Raise if any section was drafted by the local (dev-only) model: such a report never reaches a recipient."""
    dev = [HEADINGS.get(spec.slug, spec.title) for spec, review in reviews if is_dev_mode_review(review)]
    if dev:
        raise DevModeDeliveryBlocked("This weekly report is a DEV MODE draft (local model) and must not be sent or "
                                     f"published: {', '.join(dev)} hold pieces drafted by the local model.")


# ---------------------------------------------------------------------------
# Document pieces
# ---------------------------------------------------------------------------

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_NUMBERED = re.compile(r"^\s*\d+\.\s+")


def _plain(text: str) -> str:
    return _BOLD.sub(r"\1", text).replace("*", "")


def _add_text(doc, body_md: str, numbers: bool = False) -> None:
    """Paragraphs and "- " bullets of a block's text, printed as report text.

    Each inline link stays a link on its own words, as the published issues print them; there are no "[n]" markers and
    no Sources list (see ``add_report_text``).  ``numbers`` (drafted pieces only) also puts figures in house style:
    mn, bn, USD, Kshs, one decimal place, percentages too."""
    text = body_md or ""

    def para(line: str, style: Optional[str] = None) -> None:
        add_report_text(doc.add_paragraph(style=style), _plain(line), numbers)

    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [line for line in block.splitlines() if line.strip()]
        if lines and all(_NUMBERED.match(line) for line in lines):
            for line in lines:
                para(_NUMBERED.sub("", line, count=1), "List Number")
        elif lines and all(line.lstrip().startswith("- ") for line in lines):
            for line in lines:
                para(line.lstrip()[2:], "List Bullet")
        elif lines:
            head = [line for line in lines if not line.lstrip().startswith("- ")]
            para(" ".join(line.strip() for line in head))
            for line in lines:
                if line.lstrip().startswith("- "):
                    para(line.lstrip()[2:], "List Bullet")
    # No Sources list after narrative text; tables and charts keep their own source lines.


def _source_line(doc, source: dict[str, Any]):
    if source and source.get("name"):
        return small_line(doc, f"Source: {source['name']}")
    return None


def _add_table_block(doc, block: dict[str, Any]) -> None:
    source = block.get("source") or {}
    failed = [r for r in block.get("source_rows", []) if r.get("error")]
    under = (block.get("footnotes") or []) + (block.get("notes") or []) + failed + ([1] if source.get("name") else [])
    if block.get("export_grid"):
        report_table(doc, block["export_grid"], header_rows=2, title=block["title"], keep_last=bool(under))
    else:
        columns = block["columns"]
        grid = [[c["label"] for c in columns]] + [[row.get(c["key"], "") for c in columns] for row in block.get("rows", [])]
        report_table(doc, grid, title=block["title"], keep_last=bool(under))
    lines = [small_line(doc, note) for note in block.get("footnotes") or []]
    lines += [small_line(doc, note, italic=True) for note in block.get("notes") or []]
    lines += [p for p in [_source_line(doc, source)] if p is not None]
    lines += [small_line(doc, f"{r.get(block['key_field'])}: {r['error']}", color=_RED, italic=True) for r in failed]
    keep_together(lines)


def _mark(doc, text: str):
    """A review mark's run, in a left-aligned paragraph: the body is justified, which would stretch a mark's words."""
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    return p.add_run(text)


def _placeholder(doc, caption: str) -> None:
    r = _mark(doc, f"[Chart to add: {caption}]")
    r.italic, r.font.color.rgb = True, _INK


def _red_line(doc, text: str) -> None:
    r = _mark(doc, text)
    r.italic, r.font.color.rgb = True, _RED


def _uploaded_chart(doc, caption: str, upload: tuple[bytes, str, str]) -> None:
    """The analyst's uploaded image: its lead-in, then the picture no wider than the text, keeping its proportions,
    then the analyst's source line, if one was typed; none is ever filled in."""
    data, lead_in, source = upload
    para = doc.add_paragraph()
    para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    try:
        shape = para.add_run().add_picture(BytesIO(data))
    except Exception:  # noqa: BLE001 - a stored file python-docx cannot read is shown as a review line, never a crash
        para._p.getparent().remove(para._p)
        _placeholder(doc, caption)
        return _red_line(doc, UPLOAD_UNREADABLE)
    page = doc.sections[-1]
    text_width = page.page_width - page.left_margin - page.right_margin
    if shape.width > text_width:
        shape.height, shape.width = int(shape.height * text_width / shape.width), text_width
    shape._inline.docPr.set("descr", lead_in)
    para.insert_paragraph_before(lead_in).paragraph_format.keep_with_next = True
    if source:
        para.paragraph_format.keep_with_next = True      # the line below stays on the picture's page
        _source_line(doc, {"name": source})


def export_week(period: str, reviews, today: Optional[date] = None) -> Week:
    """The week whose chart uploads the export reads: the one the period names; else the week the Fixed Income review,
    then the Equities review, was drafted for; else the latest Friday, as the inputs panel and the drafts take it.

    ``reviews`` are (spec, review or None) pairs. When Fixed Income and Equities store different weeks, Fixed Income's wins."""
    friday = week_ending_of(period)
    if friday is not None:
        return Week(friday)
    by_slug = {spec.slug: review for spec, review in reviews if review is not None}
    for slug in ("fixed_income", "equities"):
        stored = by_slug[slug].section.get("week_ending") if slug in by_slug else None
        try:
            return Week(date.fromisoformat(stored))
        except (TypeError, ValueError):   # missing, not a date, or not a Friday: try the next
            continue
    return week_for(None, today)


def _uploaded_charts(week: Optional[Week], inputs_root: Optional[Union[Path, str]]) -> dict[str, tuple[bytes, str, str]]:
    """Caption to (image, lead-in, source) for each chart slot of the week with an uploaded image; the lead-in is the
    analyst's, else the slot's default sentence, never the caption; the source is the analyst's or empty."""
    if week is None:
        return {}
    out = {}
    for slot in chart_uploads.slots():
        stored = chart_uploads.image(week, slot["key"], inputs_root)
        if stored:
            out[slot["caption"]] = (stored[0], chart_uploads.lead_in(week, slot["key"], inputs_root)
                                    or chart_uploads.DEFAULT_LEAD_INS[slot["key"]],
                                    chart_uploads.source(week, slot["key"], inputs_root))
    return out


def _chart(doc, caption: str, chart: Optional[dict[str, Any]], review: CoordinatorReview,
           charts_root: Optional[Union[Path, str]], upload: Optional[tuple[bytes, str, str]] = None) -> None:
    """One chart's place in the file.  ``chart`` is the section's chart block for this caption, if the tool has one.

    * The tool's chart was drawn, is still the one in use and its stored picture verifies (the same SHA-256 check as the
      review screen's route): the picture, 6.0 in wide, with the caption as its alt text and, in its own paragraph, the
      line saying where its history comes from.
    * The analyst chose the team's own chart, or no workbook was uploaded: the placeholder and nothing else.
    * A workbook was uploaded but the chart was not drawn (the analyst accepted it as missing): the placeholder and,
      in red, why.
    * The picture is drawn but its file is changed or missing now: the placeholder and a red line, never a picture
      that cannot be verified.
    * No chart block for the caption (every chart outside this feature): the placeholder, as before.
    * An image the analyst uploaded for the slot wins over all of these: it is the team's own chart.
    """
    if upload is not None:
        return _uploaded_chart(doc, caption, upload)
    if chart is None or chart["status"] == "no_workbook" or team_chart_chosen(review, chart["chart_id"]):
        return _placeholder(doc, caption)
    if chart["status"] != "drawn":
        _placeholder(doc, caption)
        why = next((d["message"] for d in chart.get("defects", []) if d.get("blocking")), "the chart could not be drawn")
        return _red_line(doc, f"[Chart not drawn: {why}]")
    try:
        png = chart_store.read_png(review.run_id, chart["chart_id"], chart.get("png_sha256"), charts_root)
    except chart_store.ChartFileError:
        _placeholder(doc, caption)
        return _red_line(doc, PICTURE_UNVERIFIED)
    if chart.get("origin") in ("store", "reits") and chart.get("print_caption", True):
        # The section's text does not carry this chart's lead-in (the tool drew it from the history store or NSE's summaries), so it is printed here.
        doc.add_paragraph(chart["caption"]).paragraph_format.keep_with_next = True
    para = doc.add_paragraph()
    para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    para.paragraph_format.keep_with_next = True      # the line below stays on the picture's page
    shape = para.add_run().add_picture(BytesIO(png), width=CHART_WIDTH)
    shape._inline.docPr.set("descr", caption)
    source = chart.get("source") or {}
    small_line(doc, source.get("export_line") or source.get("line") or CHART_NOT_VERIFIED)


def _add_blocks(doc, review: CoordinatorReview, charts_root: Optional[Union[Path, str]] = None,
                uploads: Optional[dict[str, tuple[bytes, str, str]]] = None) -> None:
    section = review.section
    if any(b.get("role") == "findings" for b in section.get("blocks", [])):   # the Focus is the analyst's: its findings are never printed
        note = _mark(doc, GUIDE_LINE)
        note.bold, note.font.color.rgb = True, _RED
        return
    chart_after: dict[str, list[str]] = dict(section.get("chart_after") or {})
    charts = {b["caption"]: b for b in section.get("blocks", []) if b.get("kind") == "chart"}

    def place(captions: list[str]) -> None:
        for caption in captions:
            _chart(doc, caption, charts.get(caption), review, charts_root, (uploads or {}).get(caption))

    # A part that was not drafted prints nothing, and is dropped before the layout numbers the groups, so a group
    # holding only skipped parts has no heading and the numerals left run on with no gap.  The review screen lays out
    # every block (api/serialize.py), so it still lists each one.  Charts listed after a dropped part keep their place.
    drafted, prev = [], None
    for b in section.get("blocks", []):
        if b.get("kind") != "unavailable":
            drafted.append(b)
            prev = b["id"] if b.get("export") is not False else prev
        elif prev is not None and b["id"] in chart_after:
            chart_after[prev] = chart_after.get(prev, []) + chart_after.pop(b["id"])
    placed: set[str] = set()
    mp_heading_printed = False
    layout = list(real_estate_layout({**section, "blocks": drafted}, WEEKLY))
    for n, block in enumerate(layout):
        kind = block["kind"]
        if block.get("export") is False:
            continue   # shown on the review screen only; its content is inside another block's table
        if block.get("group_heading"):
            doc.add_heading(block["group_heading"], level=2)
        if kind == "table":
            _add_table_block(doc, block)
        elif kind == "narrative" and block.get("outlook"):   # Real Estate's closing outlook: bold italic, as the issue prints it
            first = len(doc.paragraphs)
            _add_text(doc, block.get("body_md") or "", numbers=True)
            for para in doc.paragraphs[first:]:
                if not para.text.startswith("Sources:") and not para.text.startswith("["):
                    for run in para.runs:
                        run.bold = run.italic = True
        elif kind == "narrative" and block.get("role"):
            _add_text(doc, block.get("body_md") or "", numbers=True)   # a Focus part: a section's heading is its group_heading, printed above
        elif kind == "narrative":
            headline = house_numbers(block.get("headline") or block.get("topic") or "")
            if block.get("group"):   # a Real Estate story under its group: "a. <headline>"
                doc.add_heading(f"{block['numeral']}. {headline}", level=3)
            else:
                doc.add_heading(headline, level=2)
            _add_text(doc, block.get("body_md") or "", numbers=True)
        elif kind == "computed" and block.get("role") == "contents":
            _add_text(doc, block["body_md"])   # the Focus's contents list: plain lines, one per paragraph
        elif kind == "computed":
            if not block.get("continues"):   # a sentence that continues the carried paragraph before it is printed there
                if not block.get("group"):   # a Real Estate paragraph sits under its group's heading, as the issue prints it
                    heading = block["title"]
                    # The published equities section uses one "Market Performance:" heading for all computed paragraphs
                    # (indices, banking, large caps, turnover) rather than separate headings per block.
                    if heading.startswith("Market Performance") and mp_heading_printed:
                        pass   # the heading was already printed for the first Market Performance block
                    else:
                        if heading.startswith("Market Performance"):
                            heading = "Market Performance:"   # normalise to the published form with the colon
                            mp_heading_printed = True
                        doc.add_heading(heading, level=2)
                _add_text(doc, block["body_md"])
            # The published report does not print a source line under computed paragraphs.
            # names = [s["name"] for s in block.get("sources") or [] if s.get("name")]
            # if names:
            #     small_line(doc, "Source: " + "; ".join(names))
        elif kind == "carried" and block.get("role") == "analyst" and not block.get("edits"):
            _red_line(doc, f"[Analyst to write: {block['title']}]")
        elif kind == "carried" and block.get("role") == "suggested":
            if not block.get("edits"):
                note = _mark(doc, SUGGESTED_NOTE)
                note.bold, note.font.color.rgb = True, _RED
            doc.add_paragraph(block["body_md"])
        elif kind == "carried" and block.get("role") == "standing":
            if not block.get("edits"):
                note = _mark(doc, CARRIED_NOTE)
                note.bold, note.font.color.rgb = True, _RED
            for line in block["body_md"].splitlines():   # the paragraph, then each list item on its own line
                if line.strip():
                    doc.add_paragraph(line.strip())
        elif kind == "carried":
            # the issue prints these as plain paragraphs: the Focus's disclaimer starts with its own word, and the closing
            # outlooks and the shilling's pressure bullets sit under their section with no label (issue #45.2026, pp. 8 and 13)
            if block.get("role") not in ("disclaimer", "analyst") and block["id"] not in UNLABELLED_CARRIED:
                doc.add_heading(block["title"], level=2)
            if not block.get("edits"):   # a paragraph the reviewer rewrote (sentence_edit.apply_paragraph) is no longer carried text
                note = _mark(doc, CARRIED_NOTE)
                note.bold, note.font.color.rgb = True, _RED
            text, tail = block["body_md"], block["id"]
            for after in layout[n + 1:]:   # the sentences worked out afresh that continue this paragraph, in order
                if after.get("continues") != tail:
                    break
                text, tail = text + " " + after["body_md"], after["id"]
            _add_text(doc, text)
        elif kind == "supplied":
            if len(section.get("blocks", [])) > 1:
                doc.add_heading(block["title"], level=2)
            _add_text(doc, block["body_md"])
        # A chart block prints nothing where it stands: its place is where its caption is listed (chart_after).
        captions = chart_after.get(block["id"]) or []
        place(captions)
        placed.update(captions)
    notes = section.get("chart_notes") or []
    place([c for c in notes if c not in placed] + [c for c in charts if c not in placed and c not in notes])


def _add_digital_payments(doc, section: dict[str, Any]) -> None:
    """The weekly Digital Payments shape: highlights and the stock table as items, then the outlook."""
    outlook = section.get("outlook") or {}
    for item in section.get("items", []):
        if item.get("kind") == "highlight":
            doc.add_heading(house_numbers(item.get("headline", "")), level=2)
            _add_text(doc, item.get("body_md") or item.get("body") or "", numbers=True)
        elif item.get("kind") == "stock_table":
            title_line(doc, TABLE_TITLE)
            rows = item.get("rows", [])
            if table_intro(rows):
                doc.add_paragraph(table_intro(rows))
            cols = table_columns(rows)
            if section.get("week_end"):
                cols = [(k, year_open_label(section) if k == "ytd_open" else label, num) for k, label, num in cols]
            grid = [[label for _, label, _ in cols]] + [[r[k] for k, _, _ in cols] for r in format_table_rows(rows)]
            average = _average_row(outlook.get("stats") or {}, cols)
            if average:
                grid.append(average)
            report_table(doc, grid, keep_last=True)
            small_line(doc, SOURCE_LINE)
    text = outlook.get("text") or (outlook.get("text_md") or "").strip("*")
    for para in [t.strip() for t in text.split("\n\n") if t.strip()]:
        add_report_text(doc.add_paragraph(), _plain(para))


def _watermark(doc) -> None:
    """A diagonal DEV MODE watermark behind every page, and the full label at the top of every page."""
    for sec in doc.sections:
        header = sec.header
        para = header.paragraphs[0] if header.paragraphs else header.add_paragraph()
        run = para.add_run(DEV_LABEL)
        run.bold, run.font.color.rgb, run.font.size = True, _RED, Pt(9)
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        pict = parse_xml(
            '<w:pict xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office">'
            '<v:shape id="DevModeWatermark" o:spid="_x0000_s2049" type="#_x0000_t136" '
            'style="position:absolute;margin-left:0;margin-top:0;width:468pt;height:117pt;rotation:315;z-index:-251658752;'
            'mso-position-horizontal:center;mso-position-horizontal-relative:margin;'
            'mso-position-vertical:center;mso-position-vertical-relative:margin" '
            'o:allowincell="f" fillcolor="#c00000" stroked="f">'
            '<v:fill opacity=".25"/>'
            f'<v:textpath style="font-family:&quot;Calibri&quot;;font-size:1pt" string="{WATERMARK}"/>'
            "</v:shape></w:pict>")
        para.add_run()._r.append(pict)


def summary_text(section: dict[str, Any]) -> str:
    """The section's summary as plain text, one item to a line: links keep their words only, "[n]" markers and
    addresses are dropped (see ``report_text``), and bullets and line breaks inside an item become spaces."""
    text = report_text(section_summary(section))
    return "\n".join(" ".join(_plain(line.strip().removeprefix("- ")) for line in item.split("\n") if line.strip())
                     for item in text.split("\n\n"))


def report_title(period: str) -> str:
    week = week_ending_of(period)
    if week is not None:
        return f"Cytonn Weekly: week ending {ordinal(week)}"
    return f"Cytonn Weekly: {period}" if period else "Cytonn Weekly"


def build_weekly_document(reviews: list[tuple[SectionSpec, CoordinatorReview]], period: str,
                          charts_root: Optional[Union[Path, str]] = None, inputs_root: Optional[Union[Path, str]] = None,
                          summary: bool = True):
    """The python-docx Document of the given sections (the caller picks them: ``exportable``), approved or not.

    ``charts_root`` is where the reviews' chart files are kept (default: under the data directory); ``inputs_root``
    is the weekly inputs store, where the week's uploaded chart images are.  ``summary`` False leaves out the
    Executive Summary (a one-section download)."""
    doc = Document()
    _style_document(doc)
    apply_report_look(doc)
    topic = focus_title(reviews)
    doc.core_properties.title = f"{topic}, Cytonn Weekly" if topic else report_title(period)
    doc.core_properties.author = "Cytonn Weekly tool"
    dev = any(is_dev_mode_review(review) for _, review in reviews)
    if dev:
        _watermark(doc)
        banner = _mark(doc, DEV_LABEL)
        banner.bold, banner.font.color.rgb = True, _RED

    title(doc, report_title(period))
    tail = "Charts are added by hand where marked; text marked as carried forward must be edited before publishing."
    if reviews and all(review.decision == APPROVED for _, review in reviews):
        decided = max((review.decided_at or "" for _, review in reviews), default="")
        on = f" (last on {day_text(date.fromisoformat(decided[:10]))})" if decided else ""
        small_line(doc, f"Every section checked and approved by the analyst{on}. " + tail)
    else:   # an approval is never claimed for a draft that has none
        small_line(doc, "Draft for review: not every section here is approved yet. " + tail)
    if summary:
        executive_summary(doc, SUMMARY_HEADING, [(HEADINGS.get(spec.slug, spec.title), summary_text(review.section))
                                                 for spec, review in reviews])

    uploads = _uploaded_charts(export_week(period, reviews), inputs_root)
    for spec, review in reviews:
        doc.add_heading(HEADINGS.get(spec.slug, spec.title), level=1)
        section = review.section
        if "blocks" in section:
            _add_blocks(doc, review, charts_root, uploads)
        else:
            _add_digital_payments(doc, section)
    scrub_dashes(doc)   # no em/en dash or spaced hyphen as punctuation anywhere in the body text, in every section
    return doc


# ---------------------------------------------------------------------------
# Writing the file
# ---------------------------------------------------------------------------

def _label(period: str) -> str:
    week = week_ending_of(period)
    if week is not None:
        return week.isoformat()
    return re.sub(r"[^A-Za-z0-9]+", "-", period).strip("-")


MAX_SLUG = 80


def slug(text: str) -> str:
    """Lowercase ASCII words joined by hyphens: accents stripped, apostrophes dropped (Kenya's is kenyas), at most
    MAX_SLUG characters, cut at a word boundary."""
    text = re.sub(r"['\u2018\u2019\u02bc`]", "", text or "")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    out = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    if len(out) > MAX_SLUG:
        cut = out[:MAX_SLUG + 1]
        out = cut.rsplit("-", 1)[0] if "-" in cut else out[:MAX_SLUG]
    return out.strip("-")


def focus_title(reviews, typed_first: bool = False) -> str:
    """The Focus of the Week title as the Word file prints it: its piece's headline, else the analyst's topic.

    ``typed_first``: the topic the analyst typed (the section's ``topic``) first, then the headline; the file
    name uses this, because the headline is drafted and changes on every redraft."""
    for spec, review in reviews:
        if spec.slug == "focus" and review is not None:
            section = review.section
            piece = next((b for b in section.get("blocks", []) if b.get("kind") == "narrative" and not b.get("role")), {})
            names = [piece.get("headline"), piece.get("topic"), section.get("topic")]
            if typed_first:
                names.insert(0, section.get("topic"))
            return " ".join(next((n for n in names if n and n.strip()), "").split())
    return ""


def file_name(period: str, topic: str = "") -> str:
    """"<focus title slug>-cytonn-weekly.docx"; with no title, "cytonn-weekly-<week ending>.docx"."""
    name = slug(topic)
    if name:
        return f"{name}-cytonn-weekly.docx"
    label = slug(_label(period))
    return f"cytonn-weekly-{label}.docx" if label else "cytonn-weekly.docx"


def export_dir(root: Optional[Union[Path, str]] = None) -> Path:
    return Path(root) if root is not None else paths.DATA_DIR / "exports" / "weekly"


def write_weekly_report(db_path: Optional[Union[Path, str]], period: str, out_dir: Optional[Union[Path, str]] = None,
                        today: Optional[date] = None, charts_root: Optional[Union[Path, str]] = None,
                        inputs_root: Optional[Union[Path, str]] = None, live: Optional[dict[str, str]] = None,
                        section: Optional[str] = None) -> Path:
    """Write the week's sections whose drafts are finished, approved or not, and return the path.  With ``section``
    (a slug) only that section is written, under its own file name.  ExportNotAllowed when nothing (or not that
    section) is finished; the message names why."""
    reviews = weekly_reviews(db_path, period, today)
    kept, left_out = exportable(reviews, live)
    if section is not None:
        spec = next((s for s, _ in reviews if s.slug == section), None)
        if spec is None:
            raise ExportNotAllowed(f"There is no weekly section called {section!r}.")
        kept = [(s, r) for s, r in kept if s.slug == section]
        if not kept:
            why = next(o for o in left_out if o.startswith(f"{spec.title} ("))
            raise ExportNotAllowed(f"This section cannot be downloaded yet: {why}.")
        name = section_file_name(spec, period, reviews, today)
    elif not kept:
        raise ExportNotAllowed(NONE_FINISHED)
    else:
        name = file_name(period, focus_title(kept, typed_first=True))
    folder = export_dir(out_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    build_weekly_document(kept, period, charts_root, inputs_root, summary=section is None).save(str(path))
    return path


def section_file_name(spec: SectionSpec, period: str, reviews, today: Optional[date] = None) -> str:
    """"Cytonn-Weekly-<Section>-<week ending>.docx", e.g. Cytonn-Weekly-Fixed-Income-2026-11-20.docx."""
    return f"Cytonn-Weekly-{spec.title.replace(' ', '-')}-{export_week(period, reviews, today).ending.isoformat()}.docx"
