"""The weekly report as one Word file: every finished section, approved or not, in the real order.

The sections here are real reviews: Fixed Income and Equities from the weekly
builders (synthetic inputs, the public bulletin), the others from the section helpers.
The .docx is checked by opening it again with python-docx.
"""

import io
from datetime import date

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from fastapi.testclient import TestClient

from api.main import create_app
from cytonn_weekly.charts import store as chart_store
from cytonn_weekly.report_sections import BY_SLUG
from cytonn_weekly.review import store as review_store
from cytonn_weekly.review.blocks import UNAVAILABLE_PART, unavailable_block
from cytonn_weekly.digital_payments.delivery import DevModeDeliveryBlocked
from cytonn_weekly.equities import weekly as eq_weekly
from cytonn_weekly.fixed_income import weekly as fi_weekly
from cytonn_weekly.weekly import export, inputs
from tests import section_helpers as sh
from tests import weekly_helpers as wh
from tests.review_helpers import LocalFakeProvider, make_review
from tests.test_weekly_equities import SYNTHETIC_BOXES
from tests.test_weekly_equities import fetchers as eq_fetchers
from tests.test_weekly_fixed_income import BULLETIN
from tests.test_weekly_fixed_income import fetchers as fi_fetchers
from tests.weekly_helpers import text_pdfs  # noqa: F401 - a fixture


@pytest.fixture(scope="module", autouse=True)
def _workbook_borrowing():
    """Written against the workbook borrowing comparison, which is off by default (net_borrowing.WORKBOOK_BORROWING)."""
    from cytonn_weekly.fixed_income import net_borrowing

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(net_borrowing, "WORKBOOK_BORROWING", True)
        yield

WEEK = wh.WEEK
PERIOD = "Week ending 2026-10-02"
ORDER = ["Fixed Income", "Equities", "Real Estate", "Digital Payments Weekly Highlights", "Focus of the Week"]


def _approve(review):
    for item in review.review_items:
        item.resolve("accept")
    review.decide("approved", review.flagged_count)
    return review


def _save(db, slug, review, approve=True):
    review.report_type, review.period = "weekly", PERIOD
    review.section.setdefault("section", slug)
    if approve:
        _approve(review)
    review_store.save_review(review, section=slug, db_path=db)
    chart_store.persist(review)   # a drawn chart's files, under the run id the save just gave it (a no-op for the rest)
    return review


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """The two computed sections, built once: (fixed income, equities)."""
    from cytonn_weekly.weekly import kcb   # what the text_pdfs fixture patches, done here at module scope

    root = tmp_path_factory.mktemp("inputs")
    real_text = kcb.pdf_text
    kcb.pdf_text = lambda b: wh.text_of(b) if b"%%synthetic-text" in b else real_text(b)
    try:
        inputs.store(WEEK, "cbk_bulletin", BULLETIN, "bulletin.pdf", root)
        inputs.store(WEEK, "fi_workbook", wh.fi_workbook_bytes(), "FI.xlsx", root)
        inputs.store(WEEK, "equities_workbook", wh.equities_workbook_bytes(), "Equities.xlsx", root)
        inputs.store(WEEK, "kcb_weekly", wh.fake_pdf(wh.kcb_weekly_text()), "weekly.pdf", root)
        inputs.store(WEEK, "kcb_daily", wh.fake_pdf(wh.kcb_daily_text(WEEK.ending)), "fri.pdf", root)
        fi = fi_weekly.build_fixed_income_review(WEEK.ending, inputs=inputs.WeeklyInputs(WEEK, root), fetchers=fi_fetchers(),
                                                 draft=wh.no_draft)
        eq = eq_weekly.build_equities_weekly_review(WEEK.ending, inputs=inputs.WeeklyInputs(WEEK, root), draft=wh.no_draft,
                                                    today=date(2026, 10, 9), fetchers=eq_fetchers(SYNTHETIC_BOXES))
    finally:
        kcb.pdf_text = real_text
    return fi, eq


def _copy(review):
    """A fresh, undecided copy of a built review (each test saves and decides its own)."""
    import copy

    return copy.deepcopy(review)


@pytest.fixture
def week(tmp_path, built):
    """A database holding the week's five sections, every one approved."""
    db = tmp_path / "app.db"
    fi, eq = built
    _save(db, "fixed_income", _copy(fi))
    _save(db, "equities", _copy(eq))
    _save(db, "real_estate", sh.real_estate_review())
    _save(db, "digital_payments", make_review())
    _save(db, "focus", sh.focus_review(topic="SSA Eurobonds"))
    return db


def _text(path_or_bytes):
    doc = Document(io.BytesIO(path_or_bytes) if isinstance(path_or_bytes, bytes) else str(path_or_bytes))
    return doc, [p.text for p in doc.paragraphs]


def test_with_nothing_drafted_the_export_is_refused_with_a_plain_reason(tmp_path):
    db = tmp_path / "app.db"
    status = export.export_status(db, PERIOD)
    assert status["ready"] is False and status["reason"] == export.NONE_FINISHED
    assert [s["state"] for s in status["sections"]] == ["not_drafted"] * 5
    assert [s["title"] for s in status["sections"]] == ORDER and status["file_name"] == "cytonn-weekly-2026-10-02.docx"
    assert status["left_out"] == [f"{t} (not started)" for t in ("Fixed Income", "Equities", "Real Estate", "Digital Payments", "Focus of the Week")]
    with pytest.raises(export.ExportNotAllowed, match="No section has a finished draft"):
        export.write_weekly_report(db, PERIOD, tmp_path / "out")
    assert not (tmp_path / "out").exists()   # nothing is written


SLUGS = ["fixed_income", "equities", "real_estate", "digital_payments", "focus"]
TITLES = dict(zip(SLUGS, ["Fixed Income", "Equities", "Real Estate", "Digital Payments", "Focus of the Week"]))


def _placeholder_of(review):
    """The same review holding nothing but placeholders."""
    if "blocks" in review.section:
        review.section["blocks"] = [{"id": "x", "kind": "unavailable", "title": "Everything", "reason": "No inputs."}]
    else:
        review.section["items"] = []
    return review


@pytest.mark.parametrize("slug", SLUGS)
@pytest.mark.parametrize("case", ["finished_unapproved", "finished_rejected", "drafting", "failed", "not_started", "placeholder"])
def test_each_section_is_exported_once_its_draft_is_finished_approved_or_not(tmp_path, built, slug, case):
    """The same rule on all five sections: approval never gates the file; drafting, failed, not started and
    placeholder-only sections are left out, named in the status and never in the file."""
    fi, eq = built
    makers = {"fixed_income": lambda: _copy(fi), "equities": lambda: _copy(eq), "real_estate": sh.real_estate_review,
              "digital_payments": make_review, "focus": lambda: sh.focus_review(topic="SSA Eurobonds")}
    week = tmp_path / "app.db"
    for other in SLUGS:
        if other != slug:
            _save(week, other, makers[other]())
        elif case == "finished_rejected":
            rejected = makers[slug]()
            rejected.report_type, rejected.period = "weekly", PERIOD
            rejected.section.setdefault("section", slug)
            rejected.decide("rejected")
            review_store.save_review(rejected, section=slug, db_path=week)
        elif case == "placeholder":
            _save(week, slug, _placeholder_of(makers[slug]()), approve=False)
        elif case != "not_started":
            _save(week, slug, makers[slug](), approve=case != "finished_unapproved")
    live = {slug: case} if case in ("drafting", "failed") else {}

    status = export.export_status(week, PERIOD, live=live)
    reason = {"drafting": "still drafting", "failed": "failed", "not_started": "not started", "placeholder": "placeholder only"}.get(case)
    assert status["ready"] is True
    assert status["left_out"] == ([f"{TITLES[slug]} ({reason})"] if reason else [])
    assert {s["slug"]: s["left_out_reason"] for s in status["sections"]}[slug] == reason
    doc, text = _text(export.write_weekly_report(week, PERIOD, tmp_path / "out", live=live))
    headings = [p.text for p in doc.paragraphs if p.style.name == "Heading 1"][1:]
    expected = [h for s, h in zip(SLUGS, ORDER) if not (reason and s == slug)]
    assert headings == expected   # the usual order, the left-out section absent
    body = "\n".join(text)
    assert not any(f"{TITLES[slug]} ({why})" in body for why in ("still drafting", "failed", "not started", "placeholder only"))
    approved_claim = any(t.startswith("Every section checked and approved") for t in text)
    assert approved_claim is (case not in ("finished_unapproved", "finished_rejected"))
    # the one-section download follows the same rule
    if reason:
        with pytest.raises(export.ExportNotAllowed, match=rf"cannot be downloaded yet: {TITLES[slug]} \({reason}\)"):
            export.write_weekly_report(week, PERIOD, tmp_path / "one", live=live, section=slug)
    else:
        path = export.write_weekly_report(week, PERIOD, tmp_path / "one", live=live, section=slug)
        assert path.name == f"Cytonn-Weekly-{TITLES[slug].replace(' ', '-')}-2026-10-02.docx"
        one, words = _text(path)
        assert [p.text for p in one.paragraphs if p.style.name == "Heading 1"] == [ORDER[SLUGS.index(slug)]]   # no summary, no other section


def test_the_api_exports_without_approval_and_serves_one_section(tmp_path, built):
    db = tmp_path / "app.db"
    _, eq = built
    _save(db, "equities", _copy(eq), approve=False)   # in review, not approved
    client = TestClient(create_app(db_path=db, load_dotenv=False, export_root=tmp_path / "exports"))
    status = client.get("/api/export/weekly", params={"period": "2026-10-02"}).json()
    assert status["ready"] is True and "Equities (not started)" not in status["left_out"]
    whole = client.post("/api/export/weekly", params={"period": "2026-10-02"})
    assert whole.status_code == 200
    assert [p.text for p in Document(io.BytesIO(whole.content)).paragraphs if p.style.name == "Heading 1"] == ["Executive Summary:", "Equities"]
    one = client.post("/api/export/weekly/equities", params={"period": "2026-10-02"})
    assert one.status_code == 200 and 'filename="Cytonn-Weekly-Equities-2026-10-02.docx"' in one.headers["content-disposition"]
    refused = client.post("/api/export/weekly/real_estate", params={"period": "2026-10-02"})
    assert refused.status_code == 409 and "Real Estate (not started)" in refused.json()["detail"]
    assert client.post("/api/export/weekly/nope", params={"period": "2026-10-02"}).status_code == 409


def test_the_export_status_counts_flagged_items_accepted_by_approving(tmp_path):
    db = tmp_path / "app.db"
    tampered = make_review(tamper=True)
    flagged = tampered.flagged_count
    assert flagged >= 2
    tampered.report_type, tampered.period = "weekly", PERIOD
    tampered.decide("approved", flagged)                       # none resolved one by one: approving accepts them
    review_store.save_review(tampered, section="digital_payments", db_path=db)
    quiet = sh.real_estate_review()
    quiet.report_type, quiet.period = "weekly", PERIOD
    quiet.decide("approved", quiet.flagged_count)
    review_store.save_review(quiet, section="real_estate", db_path=db)
    undecided = make_review(tamper=True)
    undecided.report_type, undecided.period = "weekly", PERIOD
    review_store.save_review(undecided, section="focus", db_path=db)
    counts = {s["slug"]: s["flagged_accepted_on_approval"] for s in export.export_status(db, PERIOD)["sections"]}
    assert counts == {"fixed_income": 0, "equities": 0, "real_estate": quiet.flagged_count, "digital_payments": flagged, "focus": 0}


def test_the_report_has_the_real_order_and_headings_with_a_summary_per_section(week, tmp_path):
    assert export.export_status(week, PERIOD)["ready"] is True
    path = export.write_weekly_report(week, PERIOD, tmp_path / "out")
    assert path.name == "ssa-eurobonds-cytonn-weekly.docx"   # the Focus topic the analyst typed
    doc, text = _text(path)
    headings = [p.text for p in doc.paragraphs if p.style.name == "Heading 1"]
    assert headings == ["Executive Summary:"] + ORDER
    assert text[0] == "Cytonn Weekly: week ending 2nd October 2026"
    assert doc.core_properties.title == "SSA Eurobonds, Cytonn Weekly"
    # page 1: each section's items on their own lines, the first led by its name, and no Company Updates part anywhere
    summary = text[text.index("Executive Summary:") + 1:text.index("Fixed Income")]
    assert all(t.endswith(";") and not t.endswith(".;") for t in summary)   # as #49.2026 prints every section's items
    assert [t.split(":")[0] for t in summary if t.split(":")[0] in ORDER] == ORDER[:-1]   # the Focus is the analyst's to write: it has no summary line
    assert not any("Company Updates" in t for t in text)
    assert summary[0].startswith("Fixed Income: This week, T-bills were oversubscribed, with the overall subscription rate "
                                 "increasing to 170.4%")
    assert "Section summaries for the CMS" not in text and "No summary: the published issue's section has none." not in text


def test_computed_paragraphs_tables_charts_and_marked_text_are_all_in_the_file(week, tmp_path):
    doc, text = _text(export.write_weekly_report(week, PERIOD, tmp_path / "out"))
    body = "\n".join(text)
    # the golden figures of the published week, from the public bulletin and CBK
    assert "overall subscription rate increasing to 170.4%, higher than the subscription rate of 149.0%" in body
    assert "The average interbank volumes traded decreased by 34.4% to Kshs 9.5 bn from Kshs 14.5 bn" in body
    assert "increasing the most by 75.6 bps to 7.6% from 6.9% recorded the previous week" in body
    assert "the Kenya Shilling depreciated by 10.8 bps against the US Dollar, to Kshs 129.8" in body
    assert "is 58.3% ahead of its prorated net domestic borrowing target" in body 
    # charts the tool does not draw are placeholders, where the issue puts them; the two it drew are pictures (test_weekly_export_charts.py)
    tbills = text.index("Money Markets, T-Bills Primary Auction")
    charts = [t for t in text if t.startswith("[Chart to add: ")]
    assert len(charts) == 6 and text[tbills + 2].startswith("[Chart to add: The chart below shows the yield growth rate")
    assert len(doc.inline_shapes) == 3 and not [t for t in text if t.startswith("[Chart not drawn")]
    assert sum(t == "[Carried forward from the previous issue: edit before publishing]" for t in text) == 4   # three carried paragraphs and the REITs standing text; a findings Focus prints no disclaimer
    assert not any("Not included" in t or "T-Bonds: recommended bidding range" in t for t in text)   # a skipped part prints nothing
    assert "Source: Business Daily" in text and "Source: CBK and National Treasury" in text   # tables keep their source line
    assert "*Target Price as per Cytonn Analyst estimates" in text
    # tables are Word tables
    # a block's table opens on its title, one merged row; the Digital Payments table has its numbered title line instead
    titled = [t for t in doc.tables if len({c._tc for c in t.rows[0].cells}) == 1]
    tables = {t.rows[1].cells[0].text + "|" + t.rows[1].cells[1].text: t for t in titled}
    funds = tables["Rank|Fund Manager"]
    assert len(funds.rows) == 2 + len(wh.FUNDS) and funds.rows[2].cells[2].text == "11.0%"
    universe = tables["Company|Price as at 25/09/2026"]
    assert [c.text for c in universe.rows[2].cells][:4] == ["Alpha Bank", "40.0", "42.0", "5.0%"]
    # the Eurobond table as the issue prints it: issues across, the fixed rows on top
    euro = next(t for t in titled if t.rows[2].cells[0].text == "Tenor")
    assert euro.rows[0].cells[0].text == "Cytonn Report: Kenya Eurobonds Performance"
    assert [c.text for c in euro.rows[1].cells] == ["", "2018", "2018", "2019", "2021", "2024"]
    assert [r.cells[0].text for r in euro.rows][3:7] == ["Amount Issued (USD)", "Years to Maturity", "Yields at Issue", "02-Jan-26"]
    assert [c.text for c in euro.rows[3].cells][1:] == ["1.0 bn", "1.0 bn", "1.2 bn", "1.0 bn", "1.5 bn"]
    assert not any(t.rows[1].cells[0].text == "Issue" for t in titled)   # the review-only table is not repeated
    # Digital Payments keeps its own shape: the stock table with its Average row
    stocks = next(t for t in doc.tables if t.rows[0].cells[0].text == "Company" and t.rows[0].cells[1].text == "Year Open 2026")
    assert stocks.rows[-1].cells[0].text == "Average"
    assert not doc.sections[0].header.paragraphs[0].text   # no dev mark on a normal report


def test_a_dev_mode_week_is_watermarked_and_never_sendable(week, tmp_path):
    dev = make_review(provider=LocalFakeProvider())
    _save(week, "digital_payments", dev)
    status = export.export_status(week, PERIOD)
    assert status["ready"] and status["is_dev_draft"] and status["can_send"] is False
    assert status["dev_sections"] == ["Digital Payments Weekly Highlights"] and status["dev_mode_label"] == export.DEV_LABEL
    doc, text = _text(export.write_weekly_report(week, PERIOD, tmp_path / "out"))
    assert text[0] == export.DEV_LABEL
    header = doc.sections[0].header
    assert header.paragraphs[0].text == export.DEV_LABEL
    assert 'string="DEV MODE DRAFT"' in header._element.xml and "rotation:315" in header._element.xml   # the watermark
    reviews = export.exportable(export.weekly_reviews(week, PERIOD))[0]
    with pytest.raises(DevModeDeliveryBlocked, match="Digital Payments Weekly Highlights hold pieces drafted by the local model"):
        export.refuse_to_send(reviews)


def test_the_pictures_are_read_from_the_charts_folder_the_app_was_given(week, tmp_path):
    import shutil

    elsewhere = tmp_path / "elsewhere"
    shutil.move(str(chart_store.root_dir()), str(elsewhere))      # the files now live only under the folder the app is told about
    path = export.write_weekly_report(week, PERIOD, tmp_path / "out", charts_root=elsewhere)
    assert len(Document(str(path)).inline_shapes) == 3
    client = TestClient(create_app(db_path=week, load_dotenv=False, export_root=tmp_path / "exports", charts_root=elsewhere))
    served = client.post("/api/export/weekly", params={"period": "2026-10-02"})
    assert served.status_code == 200 and len(Document(io.BytesIO(served.content)).inline_shapes) == 3
    # From the default folder, which is empty now, the same week has no pictures, and the file says so in red.
    doc = Document(str(export.write_weekly_report(week, PERIOD, tmp_path / "out2")))
    assert len(doc.inline_shapes) == 0 and [p.text for p in doc.paragraphs].count(export.PICTURE_UNVERIFIED) == 3


def test_a_normal_week_may_be_sent(week):
    export.refuse_to_send(export.exportable(export.weekly_reviews(week, PERIOD))[0])   # does not raise


def test_each_week_exports_only_its_own_sections(week, tmp_path):
    other = "Week ending 2026-09-25"
    assert [s["state"] for s in export.export_status(week, other)["sections"]] == ["not_drafted"] * 5
    with pytest.raises(export.ExportNotAllowed):
        export.write_weekly_report(week, other, tmp_path / "out")
    assert export.file_name("") == "cytonn-weekly.docx" and export.file_name("Weekly #38.2026") == "cytonn-weekly-weekly-38-2026.docx"
    assert export.report_title("Weekly #38.2026") == "Cytonn Weekly: Weekly #38.2026"


def test_the_api_reports_readiness_and_returns_the_file(week, tmp_path):
    client = TestClient(create_app(db_path=week, load_dotenv=False, export_root=tmp_path / "exports"))
    status = client.get("/api/export/weekly", params={"period": "2026-10-02"}).json()
    assert status["ready"] is True and status["period"] == PERIOD and len(status["sections"]) == 5
    r = client.post("/api/export/weekly", params={"period": "2026-10-02"})
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert 'filename="ssa-eurobonds-cytonn-weekly.docx"' in r.headers["content-disposition"]
    _, text = _text(r.content)
    assert text[0] == "Cytonn Weekly: week ending 2nd October 2026"
    assert len(Document(io.BytesIO(r.content)).inline_shapes) == 3        # the Equities charts, read through the route's own check
    assert (tmp_path / "exports" / "ssa-eurobonds-cytonn-weekly.docx").is_file()
    refused = client.post("/api/export/weekly", params={"period": "2026-09-25"})
    assert refused.status_code == 409 and refused.json()["detail"] == export.NONE_FINISHED
    assert client.get("/api/export/weekly", params={"period": "2026-10-03"}).status_code == 422


def test_nothing_in_the_app_sends_or_publishes_the_export():
    """The export hands a file to the analyst; the CMS publish step is still the untouched stub."""
    import inspect

    from api import cms_publish

    source = inspect.getsource(export)
    assert "smtplib" not in source and "cms_publish" not in source and "publish_report" not in source
    with pytest.raises(cms_publish.PublishNotAllowed):
        cms_publish.publish_report("weekly", PERIOD, [])


NOTE = "[Carried forward from the previous issue: edit before publishing]"
OUTLOOK_REF = "Rates and outlook (closing paragraph) (carried forward)"
REWRITTEN = "Rates have eased this month, and inflation stood at 6.6% in September."


def _rewrite_outlook(db, text):
    """Saves a new, approved Fixed Income review in which the closing outlook is the reviewer's own paragraph."""
    from cytonn_weekly.weekly import sentence_edit

    old = review_store.load_latest_review(section="fixed_income", db_path=db)
    new = sentence_edit.apply_paragraph(old, next(n for n, i in enumerate(old.review_items) if i.ref == OUTLOOK_REF), text).review
    _save(db, "fixed_income", new)
    return new


def test_an_unedited_carried_paragraph_keeps_its_red_line(week, tmp_path):
    _, text = _text(export.write_weekly_report(week, PERIOD, tmp_path / "out"))
    assert text.count(NOTE) == 4


def test_a_rewritten_carried_paragraph_is_exported_as_plain_text_with_no_red_line(week, tmp_path):
    _rewrite_outlook(week, REWRITTEN)
    _, text = _text(export.write_weekly_report(week, PERIOD, tmp_path / "out"))
    assert text.count(NOTE) == 3
    [paragraph] = [t for t in text if t.startswith(REWRITTEN)]
    assert "Rates and outlook (closing paragraph)" not in text                              # the issue prints no label
    assert text[text.index(paragraph) - 1] != NOTE                                          # no red line before it
    assert "is 58.3% ahead of its prorated net domestic borrowing target" in paragraph[len(REWRITTEN):]   # the borrowing sentence follows, in the same paragraph


def test_the_borrowing_sentence_is_printed_in_the_outlooks_paragraph_under_one_heading(week, tmp_path):
    _, text = _text(export.write_weekly_report(week, PERIOD, tmp_path / "out"))
    assert "Rates and outlook (closing paragraph)" not in text and "Equities outlook (closing paragraph)" not in text
    assert "Kenya Shilling: what pressures the shilling" not in text   # the issue prints these paragraphs with no label
    paragraph = next(t for t in text if "is 58.3% ahead of its prorated" in t)
    assert text[text.index(paragraph) - 1] == NOTE        # the red line stays until the analyst edits the paragraph
    assert "is 58.3% ahead of its prorated net domestic borrowing target" in paragraph
    assert sum("is 58.3% ahead of its prorated" in t for t in text) == 1      # printed once, and under no heading of its own


def test_a_re_edited_paragraph_exports_the_same_way(week, tmp_path):
    _rewrite_outlook(week, REWRITTEN)
    _rewrite_outlook(week, "Rates eased again.")
    _, text = _text(export.write_weekly_report(week, PERIOD, tmp_path / "out"))
    assert text.count(NOTE) == 3 and not any(REWRITTEN in t for t in text)
    [paragraph] = [t for t in text if t.startswith("Rates eased again.")]
    assert "is 58.3% ahead of its prorated net domestic borrowing target" in paragraph[len("Rates eased again."):]


# --- the published look (common/word_layout.py) --------------------------------------------------

def test_the_executive_summary_comes_before_the_first_section(week, tmp_path):
    doc, text = _text(export.write_weekly_report(week, PERIOD, tmp_path / "out"))
    first = next(n for n, p in enumerate(doc.paragraphs) if p.style.name == "Heading 1")
    assert doc.paragraphs[first].text == "Executive Summary:" and text.index("Executive Summary:") < text.index("Fixed Income")
    lead = doc.paragraphs[first + 1]
    assert lead.runs[0].text == "Fixed Income:" and lead.runs[0].bold


def test_the_review_copy_keeps_every_mark_with_a_dev_draft(week, tmp_path):
    _save(week, "digital_payments", make_review(provider=LocalFakeProvider()))
    doc, text = _text(export.write_weekly_report(week, PERIOD, tmp_path / "out"))
    assert text[0] == export.DEV_LABEL and 'string="DEV MODE DRAFT"' in doc.sections[0].header._element.xml
    assert text.count(NOTE) == 4 and not any(t.startswith("[Not included: ") for t in text)
    note = next(p for p in doc.paragraphs if p.text == NOTE).runs[0]
    assert note.bold and str(note.font.color.rgb) == "C00000"
    assert doc.paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.LEFT   # the dev banner


def test_every_page_has_a_page_number_and_the_headings_are_real_heading_styles(week, tmp_path):
    doc, _ = _text(export.write_weekly_report(week, PERIOD, tmp_path / "out"))
    assert 'w:instr=" PAGE "' in doc.sections[0].footer._element.xml
    assert not doc.sections[0].header.paragraphs[0].text            # the footer is the page number's; the header stays empty
    for name in ("Heading 1", "Heading 2", "Heading 3"):   # Heading 3: Real Estate's lettered stories
        style = doc.styles[name]
        assert style.font.bold and style.font.underline and str(style.font.color.rgb) == "000000"
    assert doc.styles["Normal"].paragraph_format.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY
    assert {p.style.name for p in doc.paragraphs if p.text in ORDER} == {"Heading 1"}
    header = doc.tables[0].rows[0].cells[0]
    assert 'w:fill="006C5B"' in header._tc.xml and str(header.paragraphs[0].runs[0].font.color.rgb) == "FFFFFF"


def test_the_chart_placeholders_keep_their_wording_and_look(week, tmp_path):
    doc, text = _text(export.write_weekly_report(week, PERIOD, tmp_path / "out"))
    assert [t for t in text if t.startswith("[Chart to add: ")] == [f"[Chart to add: {c}]" for c in fi_weekly.CHARTS]
    run = next(p for p in doc.paragraphs if p.text.startswith("[Chart to add: ")).runs[0]
    assert run.italic and str(run.font.color.rgb) == "1F2A44"


def test_the_review_marks_and_small_lines_are_left_aligned_not_stretched(week, tmp_path):
    doc, _ = _text(export.write_weekly_report(week, PERIOD, tmp_path / "out"))
    marks = [p for p in doc.paragraphs if p.text.startswith(("[Chart to add: ", "Source: ", "Every section checked"))
             or p.text in (NOTE, "Changes are in percentage points.")]
    kinds = {p.text.split(":")[0] for p in marks}
    assert {"[Chart to add", "Source", NOTE.split(":")[0]} <= kinds
    assert all(p.alignment == WD_ALIGN_PARAGRAPH.LEFT for p in marks), [p.text[:40] for p in marks if p.alignment != WD_ALIGN_PARAGRAPH.LEFT]
    assert doc.styles["Normal"].paragraph_format.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY   # the body stays justified


# --- a part that was not drafted (an unavailable block) is left out of the file, never off the review screen --------

def _computed(built):
    """Undecided copies of the built Fixed Income and Equities, each with at least one skipped part.  A run id is set
    so a drawn chart is looked up (and not found) in the test's own charts folder, as an unsaved review never is."""
    fi, eq = (_copy(r) for r in built)
    eq.section["blocks"].insert(1, unavailable_block("synthetic_skip", "Synthetic skipped part", "No input for it.", "Upload it."))
    for n, r in enumerate((fi, eq), 1):
        r.report_type, r.period, r.run_id = "weekly", PERIOD, n
    return [(BY_SLUG["fixed_income"], fi), (BY_SLUG["equities"], eq)]


def _paras(reviews, charts_root):
    buf = io.BytesIO()
    export.build_weekly_document(reviews, PERIOD, charts_root=charts_root, summary=False).save(buf)
    return Document(io.BytesIO(buf.getvalue())).paragraphs


def _without_skips(reviews):
    import copy

    out = copy.deepcopy(reviews)
    for _, r in out:
        r.section["blocks"] = [b for b in r.section["blocks"] if b["kind"] != "unavailable"]
    return out


def _skipped(review):
    return [b for b in review.section["blocks"] if b["kind"] == "unavailable"]


def test_skipped_fixed_income_and_equities_parts_leave_nothing_in_the_file(built, tmp_path):
    reviews = _computed(built)
    fi, eq = reviews[0][1], reviews[1][1]
    assert any(b["title"].startswith("T-Bonds: recommended bidding range") for b in _skipped(fi)) and _skipped(eq)
    paras = _paras(reviews, tmp_path)
    body = "\n".join(p.text for p in paras)
    headings = {p.text for p in paras if p.style.name.startswith("Heading")}
    assert "Not included" not in body
    for b in _skipped(fi) + _skipped(eq):
        assert b["reason"] not in body and b["unblock"] not in body and b["title"] not in headings
    # contributing nothing means exactly nothing (no blank paragraph either): the same file as with the parts deleted
    assert [p.text for p in paras] == [p.text for p in _paras(_without_skips(reviews), tmp_path)]


def test_charts_listed_after_a_skipped_part_keep_their_place(built, tmp_path):
    reviews = _computed(built)
    blocks = reviews[0][1].section["blocks"]
    n = next(i for i, b in enumerate(blocks) if b["id"] == "money_market")
    blocks[n] = unavailable_block("money_market", blocks[n]["title"], "No input for it.", "Upload it.")
    text = [p.text for p in _paras(reviews[:1], tmp_path)]
    assert [t for t in text if t.startswith("[Chart to add: ")] == [f"[Chart to add: {c}]" for c in fi_weekly.CHARTS]


def test_the_review_screen_still_lists_every_skipped_part_as_a_review_item(built, tmp_path):
    from api.serialize import serialize_review

    for spec, review in _computed(built):
        before = serialize_review(review)
        _paras([(spec, review)], tmp_path)
        assert serialize_review(review) == before   # exporting changes nothing the screen reads
        assert [b["id"] for b in before["section"]["blocks"] if b["kind"] == "unavailable"] == [b["id"] for b in _skipped(review)]
        built_skips = [b for b in _skipped(review) if b["id"] != "synthetic_skip"]   # the builder's own, with their items
        refs = {i["ref"] for i in before["review_items"] if i["kind"] == UNAVAILABLE_PART}
        assert {f"{b['title']} (not available yet)" for b in built_skips} <= refs


def test_a_week_with_nothing_skipped_exports_every_part(built, tmp_path):
    reviews = _without_skips(_computed(built))
    assert not any(_skipped(r) for _, r in reviews)
    text = [p.text for p in _paras(reviews[:1], tmp_path)]
    assert [t for t in text if t.startswith("[Chart to add: ")] == [f"[Chart to add: {c}]" for c in fi_weekly.CHARTS]
    text = [p.text for p in _paras(reviews, tmp_path)]
    assert text.count(NOTE) >= 1
    for _, r in reviews:   # every titled computed part still has its heading
        titles = {b["title"] for b in r.section["blocks"]
                  if b["kind"] == "computed" and not b.get("continues") and b.get("export") is not False}   # screen-only parts print nothing
        # The export consolidates "Market Performance: ..." headings into one "Market Performance:" heading,
        # so individual sub-titles (e.g. "Market Performance: Banking Sector index") won't appear.
        normalised = {"Market Performance:" if t.startswith("Market Performance") else t for t in titles}
        assert normalised <= set(text)


def test_the_approval_line_writes_its_date_as_the_app_does(week, tmp_path):
    import re

    from cytonn_weekly.weekly.week import day_text

    _, text = _text(export.write_weekly_report(week, PERIOD, tmp_path / "out"))
    line = text[1]
    reviews = export.exportable(export.weekly_reviews(week, PERIOD))[0]
    last = max(review.decided_at for _, review in reviews)
    assert line.startswith(f"Every section checked and approved by the analyst (last on {day_text(date.fromisoformat(last[:10]))}). ")
    assert re.search(r"\(last on \d{1,2} [A-Z][a-z]{2} \d{4}\)", line) and not re.search(r"\d{4}-\d{2}-\d{2}", line)


# --- the Focus is the analyst's: the export prints one line and never the findings ---------------------------------

FOCUS_TITLES = "Overview\nYields\nRecommendations and Conclusion"


def test_a_focus_of_findings_is_exported_as_one_line_for_the_analyst_to_write(week, tmp_path):
    _save(week, "focus", sh.focus_review(topic="SSA Eurobonds", sections=FOCUS_TITLES))
    path = export.write_weekly_report(week, PERIOD, tmp_path / "out")
    doc, text = _text(path)
    assert path.name == "ssa-eurobonds-cytonn-weekly.docx" and doc.core_properties.title == "SSA Eurobonds, Cytonn Weekly"
    start = max(n for n, p in enumerate(doc.paragraphs) if p.text == "Focus of the Week" and p.style.name == "Heading 1")
    after = [p for p in doc.paragraphs[start + 1:] if p.text.strip()]   # the Focus is the last section: everything after its heading
    assert [p.text for p in after] == ["Focus of the Week: analyst to write"] and after[0].runs[0].bold
    # the other sections' fixtures also say "grew 8.75%" and "Lending rose", so only this Focus's own words are looked for, anywhere in the file
    own = ("Overview grew 8.75%", "Yields grew 8.75%", "Section I: Overview", "Section II: Yields", "Recommendations and Conclusion")   # "Disclaimer:" is checked in the Focus section above
    assert not [t for t in text if any(w in t for w in own)] and text.count(NOTE) == 4


def test_a_prose_focus_saved_before_findings_still_exports_its_disclaimer_with_the_carried_note(week, tmp_path):
    from cytonn_weekly.common.computed import carried_block
    from cytonn_weekly.review.blocks import build_review, check_section, narrative_block

    lead = narrative_block("focus_lead", {"brief_id": "focus_lead", "topic": "SSA Eurobonds", "headline": "Lead paragraph",
                                           "body": "The lead.", "body_md": "The lead.", "links": [], "claims": [], "warnings": [],
                                           "search_scope": None, "preferred_domains": [], "drafted_by": "fake:test",
                                           "role": "lead", "numeral": ""})
    disclaimer = {**carried_block("focus_disclaimer", "Disclaimer", "Disclaimer: Past performance is not a guide.",
                                  {"issue_id": 894, "url": "u", "published": "2026-10-25"}), "role": "disclaimer", "numeral": ""}
    content = {"section": "focus", "title": "Focus of the Week", "topic": "SSA Eurobonds", "week_start": "2026-10-03",
               "week_end": "2026-10-09", "blocks": [lead, disclaimer], "pieces_found": 1, "pieces_expected": 1, "shortfall": 0, "warnings": []}
    _save(week, "focus", build_review(content, check_section(content)))
    _, text = _text(export.write_weekly_report(week, PERIOD, tmp_path / "out"))
    at = text.index("Disclaimer: Past performance is not a guide.")
    assert text[at - 1] == NOTE and text.count(NOTE) == 5 and "The lead." in text


def test_the_executive_summary_has_no_focus_line_when_the_focus_is_findings(week, tmp_path):
    _save(week, "focus", sh.focus_review(topic="SSA Eurobonds", sections=FOCUS_TITLES))
    doc, text = _text(export.write_weekly_report(week, PERIOD, tmp_path / "out"))
    summary = text[text.index("Executive Summary:") + 1:text.index("Fixed Income")]
    assert not any(t.startswith("Focus of the Week:") for t in summary)


def test_a_focus_saved_before_the_structure_still_opens_and_exports_as_before(week, tmp_path):
    from api.serialize import serialize_review

    old = _save(week, "focus", sh.old_focus_review(topic="SSA Eurobonds"))
    shown = serialize_review(old)
    assert [b["kind"] for b in shown["section"]["blocks"]] == ["narrative"] and shown["review_items"]
    path = export.write_weekly_report(week, PERIOD, tmp_path / "out")
    doc, text = _text(path)
    assert path.name == "ssa-eurobonds-cytonn-weekly.docx" and doc.core_properties.title == "SSA Eurobonds: a development, Cytonn Weekly"
    focus = [p for p in doc.paragraphs][max(n for n, p in enumerate(doc.paragraphs) if p.text == "Focus of the Week") + 1:]
    assert (focus[0].style.name, focus[0].text) == ("Heading 2", "SSA Eurobonds: a development")
    assert focus[1].text == "During the week, SSA Eurobonds grew 8.75% in 2026. Lending rose to Kshs 30.1 bn."   # house style
    assert text[text.index("Executive Summary:") + 1:text.index("Fixed Income")][-1] == (
        "Focus of the Week: During the week, SSA Eurobonds grew 8.75% in 2026. Lending rose to Sh30.1 billion;")
