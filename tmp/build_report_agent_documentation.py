from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


OUT = Path(r"C:\Users\Misiko\OneDrive\Documents\Project\Cytonn_Weekly\documentation\cytonn-report-drafting-agent-product-specification.docx")


def set_cell_shading(cell, fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill)
    tc_pr.append(shd)


def set_cell_border(cell, color="D9D9D9"):
    tc_pr = cell._tc.get_or_add_tcPr()
    borders = tc_pr.first_child_found_in("w:tcBorders")
    if borders is None:
        borders = OxmlElement("w:tcBorders")
        tc_pr.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        tag = "w:" + edge
        element = borders.find(qn(tag))
        if element is None:
            element = OxmlElement(tag)
            borders.append(element)
        element.set(qn("w:val"), "single")
        element.set(qn("w:sz"), "4")
        element.set(qn("w:color"), color)


def set_cell_margins(cell, top=100, start=120, bottom=100, end=120):
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for m, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn("w:" + m))
        if node is None:
            node = OxmlElement("w:" + m)
            tc_mar.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def format_run(run, bold=False, italic=False, size=None, color=None):
    run.bold = bold
    run.italic = italic
    run.font.name = "Aptos"
    run._element.rPr.rFonts.set(qn("w:ascii"), "Aptos")
    run._element.rPr.rFonts.set(qn("w:hAnsi"), "Aptos")
    if size:
        run.font.size = Pt(size)
    if color:
        run.font.color.rgb = RGBColor(*color)


def paragraph(doc, text="", style=None, before=0, after=6):
    p = doc.add_paragraph(style=style)
    p.paragraph_format.space_before = Pt(before)
    p.paragraph_format.space_after = Pt(after)
    p.paragraph_format.line_spacing = 1.12
    if text:
        format_run(p.add_run(text), size=10.5)
    return p


def bullet(doc, text, level=0):
    p = doc.add_paragraph(style="List Bullet" if level == 0 else "List Bullet 2")
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.line_spacing = 1.05
    format_run(p.add_run(text), size=10.25)
    return p


def table(doc, headers, rows, widths):
    t = doc.add_table(rows=1, cols=len(headers))
    t.autofit = False
    t.style = "Table Grid"
    hdr = t.rows[0]
    for idx, label in enumerate(headers):
        cell = hdr.cells[idx]
        cell.width = Inches(widths[idx])
        set_cell_shading(cell, "173F35")
        set_cell_border(cell)
        set_cell_margins(cell)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        p = cell.paragraphs[0]
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(label)
        format_run(r, bold=True, size=9.25, color=(255, 255, 255))
    for row_index, row in enumerate(rows):
        cells = t.add_row().cells
        for idx, value in enumerate(row):
            cell = cells[idx]
            cell.width = Inches(widths[idx])
            set_cell_border(cell)
            set_cell_margins(cell)
            if row_index % 2 == 1:
                set_cell_shading(cell, "F3F7F5")
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.03
            format_run(p.add_run(value), size=9.1)
    for row in t.rows:
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
    doc.add_paragraph().paragraph_format.space_after = Pt(2)
    return t


def add_heading(doc, text, level=1):
    p = doc.add_paragraph(style=f"Heading {level}")
    p.paragraph_format.space_before = Pt(15 if level == 1 else 10)
    p.paragraph_format.space_after = Pt(5)
    p.paragraph_format.keep_with_next = True
    r = p.add_run(text)
    format_run(r, bold=True, size=14 if level == 1 else 11.5, color=(0, 0, 0))
    return p


def add_page_number(paragraph):
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = paragraph.add_run("Page ")
    format_run(run, size=8.5, color=(90, 90, 90))
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    paragraph._p.append(fld)


def build():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    sec = doc.sections[0]
    sec.top_margin = Inches(0.65)
    sec.bottom_margin = Inches(0.65)
    sec.left_margin = Inches(0.75)
    sec.right_margin = Inches(0.75)

    styles = doc.styles
    styles["Normal"].font.name = "Aptos"
    styles["Normal"]._element.rPr.rFonts.set(qn("w:ascii"), "Aptos")
    styles["Normal"]._element.rPr.rFonts.set(qn("w:hAnsi"), "Aptos")
    styles["Normal"].font.size = Pt(10.5)
    for name in ("Title", "Heading 1", "Heading 2", "Heading 3"):
        styles[name].font.name = "Aptos Display" if name != "Normal" else "Aptos"
        styles[name]._element.rPr.rFonts.set(qn("w:ascii"), styles[name].font.name)
        styles[name]._element.rPr.rFonts.set(qn("w:hAnsi"), styles[name].font.name)
        styles[name].font.color.rgb = RGBColor(0, 0, 0)

    footer = sec.footer.paragraphs[0]
    add_page_number(footer)

    title = doc.add_paragraph(style="Title")
    title.paragraph_format.space_after = Pt(5)
    title.paragraph_format.keep_with_next = True
    format_run(title.add_run("Cytonn Report Drafting Agent Product Specification"), bold=True, size=21, color=(0, 0, 0))
    sub = doc.add_paragraph()
    sub.paragraph_format.space_after = Pt(14)
    format_run(sub.add_run("A conversation first system for data grounded report drafting and Word delivery"), size=11, color=(75, 75, 75))

    paragraph(doc, "Purpose", before=0, after=3).runs[0].bold = True
    paragraph(doc, "This document defines the proposed evolution of Cytonn Weekly from a workbook assisted drafting workflow into a conversational report drafting agent. The agent will collect and validate figures from approved sources, request only the missing files or snippets, draft the selected report in Cytonn style, preserve evidence for every factual claim, and create a Word document once the work is approved.", after=10)

    add_heading(doc, "1. Product Decision")
    paragraph(doc, "The product is not a general purpose chatbot. It is a constrained report drafting agent whose job is to turn approved data and evidence into Cytonn reports. The agent may explain, calculate, summarize, request evidence, and propose wording. It must not invent sources, figures, table cells, chart series, or investment conclusions.")
    paragraph(doc, "The current workbooks should be retired from the normal drafting path. They may remain available temporarily as reference uploads during migration, but no report should depend on a workbook being updated before it can be drafted.")

    add_heading(doc, "2. Intended User Experience")
    paragraph(doc, "The experience should feel like a focused conversation with an analyst assistant. A user starts with a natural request, and the agent guides the report to completion.")
    table(doc, ["User says", "Agent does"], [
        ("Create the Weekly report for week ending 20 November 2026.", "Selects the Weekly template, creates the evidence checklist, gathers accessible public data, and reports only the remaining gaps."),
        ("What do you still need?", "Explains missing figures by section and asks for the smallest useful file, PDF page, screenshot, pasted table, or decision."),
        ("Use this Business Daily page for the money market fund table.", "Extracts the table from the uploaded image or PDF, records it as analyst supplied evidence, and shows any uncertain cells for confirmation."),
        ("Draft Fixed Income now.", "Builds a structured draft, tables, chart proposals, citations, checks, and a concise list of unresolved points."),
        ("Make the wording more concise but keep all figures.", "Rewrites prose only, preserving approved numerical values and evidence links."),
        ("Create the final Word report.", "Checks approval status, freezes the selected version, renders the report, and produces a .docx file."),
    ], [2.15, 4.85])

    add_heading(doc, "3. Operating Workflow")
    for item in [
        "Request. The user names the report type, period, and optionally a topic or focus area.",
        "Plan. The agent loads the relevant report template, required sections, expected tables, charts, and source requirements.",
        "Evidence gathering. It retrieves permitted public data and asks the user for items that are paywalled, unavailable, or ambiguous.",
        "Extraction and validation. It normalizes dates, units, currencies, comparison periods, and calculations; disagreements become review items instead of silent choices.",
        "Structured drafting. It creates narrative blocks, tables, chart specifications, and source notes from the evidence record.",
        "Review. The user can approve, edit, replace evidence, omit a block, or ask for a new draft at section or full report level.",
        "Export. The agent generates the approved Word document and retains the exact evidence and version used.",
    ]:
        bullet(doc, item)

    add_heading(doc, "4. Report Types and Existing Coverage")
    paragraph(doc, "The codebase already recognizes the following report families. Their structures are similar enough to share a common drafting engine, but each requires its own template, data contract, and validation rules.")
    table(doc, ["Report type", "Primary sections", "Current position", "Target state"], [
        ("Weekly", "Fixed Income, Equities, Real Estate, Digital Payments, Focus of the Week", "Most complete current workflow; Word export exists; parts still rely on workbooks or analyst inputs.", "First workbook free production workflow and first conversational release."),
        ("Monthly", "Fixed Income, Equities, Real Estate, Digital Payments", "Recognized but each section is currently blocked pending source and calculation definitions.", "Template plus month end data contracts after Weekly is reliable."),
        ("Quarterly", "Executive Summary, Global Markets, SSA, Kenya Macro, Fixed Income, Equities, Real Estate, Digital Payments", "Partial builders and tables exist; many sections remain unavailable or incomplete.", "Add after Weekly and Monthly data contracts are proven."),
        ("Half year", "Same broad structure as Quarterly", "Partial periodic support exists.", "Use the periodic engine with half year calculations and reference samples."),
        ("Annual", "Executive Summary, Global Markets, SSA, Kenya Macro, Fixed Income, Equities, Real Estate", "Partial periodic support exists; historic reference has no Digital Payments section.", "Add as an annual template with year end source rules."),
        ("Companion research", "Topic specific sections published as Focus of the Week", "Registered as stubs because they require bespoke Cytonn analysis.", "Treat as assisted research and drafting after core reports are stable."),
    ], [1.0, 2.15, 2.05, 1.8])

    add_heading(doc, "5. Workbook Retirement")
    paragraph(doc, "A workbook contains a mixture of raw figures, transformations, calculation rules, historical series, chart inputs, and editorial assumptions. Removing it safely requires making each of those elements explicit rather than merely replacing a file upload with an LLM prompt.")
    table(doc, ["Workbook function", "Replacement in the agent"], [
        ("Raw figures", "Canonical fetcher or approved uploaded evidence."),
        ("Manual figures not published elsewhere", "Typed analyst input with an explicit owner, date, units, and review state."),
        ("Calculation formulas", "Versioned calculation functions with test cases and displayed working."),
        ("Historical series", "Stored normalized time series with source and retrieval date."),
        ("Tables", "Schema driven tables populated from validated figures, never free form model output."),
        ("Charts", "Chart specifications driven by approved series, style settings, labels, sources, and narrative takeaway."),
        ("Editorial assumptions", "Report template rules and style guide, reviewed separately from numerical data."),
    ], [2.35, 4.5])
    paragraph(doc, "Migration principle: retain workbook parsers only as transitional comparison tools. For each existing workbook output, prove that a source based data contract reproduces the required report value before the workbook input is removed.")

    add_heading(doc, "6. Data and Evidence Model")
    paragraph(doc, "Every report block must be traceable. A paragraph should never be the only record of a fact. The system should store a normalized evidence item before it stores the prose that uses it.")
    table(doc, ["Record", "Required fields", "Why it matters"], [
        ("Source", "URL or uploaded file, publisher, retrieval date, access type, document date", "Identifies where information came from and whether automation was permitted."),
        ("Extracted figure", "Metric, value, unit, period, source location, extraction confidence", "Makes tables and numerical claims reproducible."),
        ("Calculation", "Inputs, formula, rounding rule, output, comparison period", "Prevents hidden spreadsheet logic and makes checks explainable."),
        ("Narrative claim", "Text, supporting figures and sources, claim type, approval status", "Stops unsupported prose from reaching the report."),
        ("Chart specification", "Series, dates, units, chart type, title, source note, approved takeaway", "Prevents charts from being decorative or inconsistent with the narrative."),
        ("Review decision", "Reviewer, decision, comment, timestamp, replacement evidence if any", "Creates an auditable route from draft to export."),
    ], [1.35, 3.2, 2.3])

    add_heading(doc, "7. Source Policy")
    paragraph(doc, "The agent should use a source hierarchy. It should automatically retrieve only sources that are permitted and technically reliable. Restricted, paywalled, scanned, or ambiguous materials should be requested from the user as uploads rather than scraped around.")
    table(doc, ["Category", "Examples", "Agent behaviour"], [
        ("Official and regulatory", "CBK, NSE, KNBS, Treasury, CMA, Parliament, KRA, EPRA", "Fetch directly where a stable source is available; retain the original file or response and source location."),
        ("Company primary sources", "Investor relations releases, results, filings, and approved company pages", "Use before media summaries for company specific claims."),
        ("Market data", "Yahoo Finance, approved exchange or market data services", "Use only for defined fields and apply documented date and close price rules."),
        ("Research and sector sources", "Approved real estate, international, and institutional sources", "Use according to the report section's source policy and cite each claim."),
        ("Restricted or non automatable", "Business Daily, Daily Nation e paper, Bloomberg, screenshots, PDF clippings", "Ask the user to upload a page, PDF, screenshot, or pasted text; mark the data as user supplied evidence."),
    ], [1.35, 2.8, 2.7])

    add_heading(doc, "8. Tables and Charts")
    paragraph(doc, "Tables and charts must be first class report blocks rather than images or language model guesses. The agent can propose a chart, but it must show the underlying data and intended analytical point before rendering it.")
    for item in [
        "Tables are generated from schemas that define columns, units, ordering, totals, notes, and source lines.",
        "A chart proposal names the title, location in the report, series, date window, units, chart type, source, and one sentence explaining the insight it supports.",
        "The user may approve, edit, replace, or remove a proposed table or chart independently of the surrounding prose.",
        "Every rendered table and chart retains a link to its evidence and calculation records for later review.",
    ]:
        bullet(doc, item)

    add_heading(doc, "9. Guardrails and Approval")
    table(doc, ["Rule", "Expected behaviour"], [
        ("No invented facts", "The agent must ask for evidence or mark a block unavailable when it cannot support a factual claim."),
        ("No hidden calculation", "Derived figures show their inputs, formula, date rule, and rounding rule."),
        ("No automatic use of restricted content", "The agent requests an upload instead of attempting to bypass a publisher's access controls."),
        ("Separate fact and judgement", "A sourced factual statement, analyst interpretation, and recommendation are stored and reviewed as different claim types."),
        ("Human approval before final export", "Approval may be configured per section, per block, or for the full report, but final export uses only the approved version."),
        ("Versioned export", "The Word document records the report period and a stable report version so it can be reconstructed later."),
    ], [2.1, 4.75])

    add_heading(doc, "10. Delivery Roadmap")
    table(doc, ["Phase", "Outcome", "Scope"], [
        ("1. Weekly workbook free", "A complete Weekly report can be drafted and exported without updated Excel workbooks.", "Replace each workbook dependent figure with a source, analyst input, or explicit unavailable state."),
        ("2. Conversational report workspace", "Users create, guide, review, and revise reports entirely through chat.", "Report request, evidence questions, progress, draft review, and export command."),
        ("3. Structured report engine", "Narrative, tables, and charts use shared report blocks and evidence records.", "Templates, data contracts, claim links, calculation checks, and Word rendering."),
        ("4. Monthly", "Monthly report drafted from its own month end source rules.", "Resolve currently blocked data definitions and chart requirements."),
        ("5. Periodic reports", "Quarterly, Half year, and Annual Markets Reviews use the same engine.", "Implement remaining source parsers, calculation rules, and report templates."),
        ("6. Companion research", "Bespoke research reports receive evidence assisted drafting support.", "Research plan, user directed analysis, and stricter review for interpretations and recommendations."),
    ], [1.35, 2.75, 2.75])

    add_heading(doc, "11. Decisions Needed Before Build")
    paragraph(doc, "The Weekly implementation can begin after the decisions below are made. The later report types need their own examples and data contracts, but they do not need to delay the first release.")
    for item in [
        "Provide one approved reference report for each report type: Weekly, Monthly, Quarterly, Half year, Annual, and companion research.",
        "Provide the current Word template or a representative editable Word file that defines page setup, headers, footers, type styles, table styling, chart colours, and file naming.",
        "For every workbook derived table or chart, identify the canonical source, the fields required, the calculation rule, and an acceptable uploaded fallback.",
        "Confirm whether the agent may make recommendations and outlooks, or whether it may only summarize evidence and propose wording for an analyst to approve.",
        "Confirm the approval model: section by section, table and chart by table and chart, or only one final full report approval.",
        "Confirm who can upload restricted content and whether those uploads may be reused in later reports.",
    ]:
        bullet(doc, item)

    add_heading(doc, "12. First Build Milestone")
    paragraph(doc, "The first production milestone is a workbook free Weekly report. A user asks the agent to create a report for a specified week. The agent retrieves permitted data, asks for the minimum missing evidence, drafts all five Weekly sections, produces reviewable tables and chart proposals, collects approval, and creates the final Word document.")
    paragraph(doc, "Success means an analyst can complete a real Weekly report without opening or updating any workbook, while every material figure and narrative claim remains traceable to a canonical source or a clearly labelled uploaded input.")

    add_heading(doc, "13. Basis for This Specification")
    paragraph(doc, "This specification is based on the current repository's report registry, source policies, Weekly input and export workflows, and the supplied sample report. The implementation must keep the existing system's strongest property: it flags missing or unsupported inputs instead of fabricating content.")
    for ref in [
        "Repository guidance: CLAUDE.md",
        "Periodic report structures and open requirements: backend/src/cytonn_weekly/periodic/CLAUDE.md",
        "Report type and section registry: backend/src/cytonn_weekly/report_types.py and report_sections.py",
        "Weekly inputs and export: backend/src/cytonn_weekly/weekly/inputs.py and export.py",
        "Reference report: Nairobi Metropolitan Area Mixed Use Developments Report 2026 and Cytonn Weekly 46.2026",
    ]:
        bullet(doc, ref)

    doc.core_properties.title = "Cytonn Report Drafting Agent Product Specification"
    doc.core_properties.subject = "Workbook free conversational report drafting system"
    doc.core_properties.author = "Cytonn Weekly project"
    doc.save(OUT)


if __name__ == "__main__":
    build()
