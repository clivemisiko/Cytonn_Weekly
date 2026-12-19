import io
from datetime import date
from pathlib import Path

from docx import Document

from cytonn_weekly.review.blocks import CARRIED_TEXT, COMPUTED_FIGURE
from cytonn_weekly.review import store as review_store
from cytonn_weekly.review.model import CLEAN, FLAGGED
from cytonn_weekly.real_estate import review_run
from cytonn_weekly.real_estate.review_run import build_real_estate_review, industry_briefs, standing_text
from cytonn_weekly.report_sections import BY_SLUG
from cytonn_weekly.weekly import export, sentence_edit
from cytonn_weekly.weekly.previous_issue import Issue
from cytonn_weekly.weekly.summaries import section_summary
from tests import section_helpers as sh

PERIOD = "Week ending 2026-09-25"
BENEFITS = "REITs offer various benefits to investors, including liquidity and diversification."
ISSUE = Issue(issue_id=899, published=date(2026, 11, 15), sections={"real-estate": {"name": "Real Estate", "body": (
    "<p>Hospitality news.</p><p>" + BENEFITS + "</p><p>Additional general challenges include:</p><p>High entry costs</p>"
    "<p>Low liquidity</p><p>Together, these challenges continue to limit the performance of Kenyan REITs.</p>"
    "<p>We expect the performance of the sector to remain resilient.</p>")}})


def _build(**kw):
    sh.confirm_snips()
    return build_real_estate_review(provider=sh.FakeNarrativeProvider(no_story={"hospitality"}), today=sh.TODAY,
                                    fetch_reits=lambda _today: sh.reits(), **kw)


def _block(review, block_id):
    return next(b for b in review.section["blocks"] if b["id"] == block_id)


def test_the_reit_prices_are_a_computed_paragraph_whose_figures_check_clean():
    review = _build(fetch_previous_issue=lambda _day: None)
    block = _block(review, "reits_prices")
    assert block["kind"] == "computed" and block["sector"] == "reits"
    assert block["body_md"] == (
        "On the Nairobi Securities Exchange (NSE) Unquoted Securities Platform (USP), Acorn D-REIT and Acorn I-REIT traded at "
        "Kshs 29.7 and Kshs 24.4 per unit, respectively, as at 25th September 2026. Since its inception, Acorn D-REIT has recorded a "
        "48.3% gain from its initial price of Kshs 20.0 per unit.\n\nSince its inception, Acorn I-REIT has recorded a 22.2% gain from "
        "its initial price of Kshs 20.0 per unit.\n\nMeanwhile, ILAM Fahari I-REIT closed at Kshs 13.8 per unit as at 25th September "
        "2026, representing a 31.0% decline from its inception price of Kshs 20.0.")
    figures = [i for i in review.review_items if i.kind == COMPUTED_FIGURE and "REIT" in i.ref]
    assert len(figures) == 6 and all(i.status == CLEAN for i in figures)


def test_the_summary_ends_with_the_reit_item_as_issue_49_prints_it():
    review = _build(fetch_previous_issue=lambda _day: None)
    items = section_summary(review.section).split("\n\n")
    assert len(items) > 1 and items[-1] == (
        "On the Nairobi Securities Exchange (NSE) Unquoted Securities Platform (USP), Acorn D-REIT and Acorn I-REIT traded at "
        "Kshs 29.7 and Kshs 24.4 per unit, respectively, as at 25th September 2026. Additionally, ILAM Fahari I-REIT traded at "
        "Kshs 13.8 per unit, a 31.0% loss from its Kshs 20.0 inception price;")
    # the section's own paragraph keeps the Acorn gains, which #49.2026 prints there
    assert "48.3% gain" in _block(review, "reits_prices")["body_md"]


def test_the_reit_item_names_only_the_reits_with_a_price():
    from cytonn_weekly.real_estate import review_run
    reits = sh.reits()
    reits["rows"] = [r for r in reits["rows"] if r["reit"] == "FAHARI"]
    assert review_run.reits_prices_block(reits)["summary"] == (
        "ILAM Fahari I-REIT traded at Kshs 13.8 per unit as at 25th September 2026, a 31.0% loss from its Kshs 20.0 inception price.")
    reits["rows"] = [dict(r, price=None) for r in reits["rows"]]
    assert review_run.reits_prices_block(reits) is None



def test_the_parts_only_the_analyst_can_write_are_flagged_and_printed_as_red_lines():
    review = _build(fetch_previous_issue=lambda _day: None)
    mine = [b for b in review.section["blocks"] if b.get("role") == "analyst"]
    assert [b["id"] for b in mine] == ["industry_closing"]   # no hospitality piece (no story), so no "going forward"
    flagged = {i.ref for i in review.review_items if i.kind == CARRIED_TEXT and i.status == FLAGGED}
    assert {f"{b['title']} (analyst to write)" for b in mine} <= flagged
    assert any(r.endswith("(carried forward)") for r in flagged)   # the standing text is real carried text and keeps its label
    review.report_type, review.period = "weekly", PERIOD
    buf = io.BytesIO()
    export.build_weekly_document([(BY_SLUG["real_estate"], review)], PERIOD).save(buf)
    text = [p.text for p in Document(io.BytesIO(buf.getvalue())).paragraphs]
    assert f"[Analyst to write: {review_run.INDUSTRY_CLOSING}]" in text
    assert export.SUGGESTED_NOTE in text and any(t.startswith(review_run.OUTLOOK_OPENING) for t in text)


def test_an_analyst_to_write_part_can_be_written_by_editing_it():
    review = _build(fetch_previous_issue=lambda _day: None)
    review.report_type, review.period = "weekly", PERIOD
    title = f"{review_run.REITS_OUTLOOK} (suggested, edit it)"
    index = next(n for n, i in enumerate(review.review_items) if i.ref == title)
    edited = sentence_edit.apply_paragraph(review, index, "We expect REIT performance to remain muted.")
    assert _block(edited.review, "outlook_reits")["body_md"] == "We expect REIT performance to remain muted."


def test_industry_reports_are_one_piece_each():
    sh.confirm_snips(("residential",))
    for n in range(2):
        label = review_run.snips.LABELS["industry"]
        review_run.source_store.from_snip(f"image-{n}".encode(), ".png", f"Report {n} figures.", label, sh.TODAY, sh.TODAY.isoformat(), f"r{n}.png")
    briefs = industry_briefs(sh.TODAY)
    assert [b.id for b in briefs] == ["industry", "industry_2"] and all(len(b.source_ids) == 1 and b.takeouts for b in briefs)
    assert briefs[0].source_ids != briefs[1].source_ids


def test_the_standing_text_is_read_from_the_previous_issue_when_no_review_is_approved():
    block = _block(_build(fetch_previous_issue=lambda _day: ISSUE), "standing")
    assert not block.get("placeholder") and block["carried_from"]["issue_id"] == 899
    assert block["body_md"].splitlines() == [
        BENEFITS, "Additional general challenges include:", "i. High entry costs", "ii. Low liquidity",
        "Together, these challenges continue to limit the performance of Kenyan REITs."]


def test_the_standing_text_is_a_placeholder_when_nothing_holds_it():
    block = _block(_build(fetch_previous_issue=lambda _day: None), "standing")
    assert block["placeholder"] and block["body_md"] == review_run.PLACEHOLDER
    assert standing_text(["Nothing here."]) is None


def test_an_approved_review_comes_before_the_previous_issue_and_an_unapproved_one_is_ignored(tmp_path):
    db = tmp_path / "app.db"
    first = _build(fetch_previous_issue=lambda _day: ISSUE, db_path=db)
    first.report_type, first.period = "weekly", PERIOD
    review_store.save_review(first, section="real_estate", db_path=db)   # saved, not approved: it must not be used
    other = Issue(issue_id=900, published=date(2026, 11, 16), sections={"real-estate": {"name": "Real Estate", "body": (
        "<p>REITs offer various benefits, from the newer issue.</p><p>Additional general challenges include:</p><p>Few buyers</p>")}})
    block = _block(_build(fetch_previous_issue=lambda _day: other, db_path=db), "standing")
    assert block["carried_from"]["issue_id"] == 900   # the issue, because the saved review is undecided
    for i in first.review_items:
        i.resolve("accept")
    first.decide("approved", first.flagged_count)
    review_store.save_review(first, section="real_estate", db_path=db)
    block = _block(_build(fetch_previous_issue=lambda _day: other, db_path=db), "standing")
    assert "approved Real Estate review" in block["carried_from"]["note"] and block["body_md"].startswith(BENEFITS)


def _prices_of_27_november():
    """NSE's summaries of 27 November 2026, 5 December 2025 (the last of that year) and 21 November 2025, as read on 2026-12-14."""
    rows = [{"reit": k, "name": n, "price": p, "ytd_base_price": b, "year_ago_price": b, "volume": 0.0}
            for k, n, p, b in (("ACORN_D", "Acorn D-REIT", 29.65, 27.36), ("ACORN_I", "Acorn I-REIT", 24.44, 23.24),
                               ("FAHARI", "ILAM Fahari I-REIT", 13.8, 11.0))]
    return {"as_of": "2026-11-27", "source_url": "https://www.nse.co.ke/x.pdf", "ytd_base_as_of": "2025-12-05",
            "year_ago_as_of": "2025-11-21", "prior_as_of": "2026-11-20", "rows": rows, "warnings": []}


def _issue(day, d, i, f):
    """The REIT sentences of #49.2026 that carry the totals, its doubled "th" included."""
    return Issue(issue_id=902, published=date(2026, 12, 6), sections={"real-estate": {"name": "Real Estate", "body": (
        f"<p>Acorn D-REIT and Acorn I-REIT traded at Kshs 29.7 and Kshs 24.4 per unit, respectively, as at {day}. On a Year-to-Date (YTD) "
        f"basis, it rose.</p><p>In terms of cumulative trading activity, ACORN I-REIT, ACORN D-REIT and ILAM Fahari I-REIT have recorded total "
        f"traded volumes of {i} mn, {d} mn and {f} mn units, respectively. Notably, there were no units traded.</p>")}})


LAST = _issue("27<sup>th</sup> th November 2026", "13.8", "46.5", "1.2")


def test_the_reit_paragraphs_print_the_changes_and_volumes_in_issue_49s_order():
    block = review_run.reits_prices_block(_prices_of_27_november(), date(2026, 12, 11), review_run.printed_totals(LAST))
    assert block["body_md"].split("\n\n") == [
        "On the Nairobi Securities Exchange (NSE) Unquoted Securities Platform (USP), Acorn D-REIT and Acorn I-REIT traded at Kshs 29.7 and "
        "Kshs 24.4 per unit, respectively, as at 27th November 2026. On a Year-to-Date (YTD) basis, Acorn D-REIT's unit price increased by "
        "8.4% from Kshs 27.36 as at 5th December 2025. On a year-on-year (y/y) basis, the unit price gained 8.4% from Kshs 27.36 recorded on "
        "21st November 2025. Since its inception, the D-REIT has recorded a 48.3% gain from its initial price of Kshs 20.0 per unit.",
        "Similarly, Acorn I-REIT's unit price increased by 5.2% YTD to Kshs 24.4 as at 27th November 2026 from Kshs 23.24 as at 5th December "
        "2025. On a y/y basis, the unit price gained 5.2% from Kshs 23.24 recorded on 21st November 2025. Since its inception, the I-REIT has "
        "recorded a 22.2% gain from its initial price of Kshs 20.0 per unit.",
        "Meanwhile, ILAM Fahari I-REIT closed at Kshs 13.8 per unit as at 27th November 2026, representing a 31.0% decline from its inception "
        "price of Kshs 20.0. On a YTD basis, its unit price increased by 25.5% from Kshs 11.0 as at 5th December 2025. On a y/y basis, its unit "
        "price gained 25.5% from Kshs 11.0 recorded on 21st November 2025.",
        "In terms of cumulative trading activity, Acorn I-REIT, Acorn D-REIT and ILAM Fahari I-REIT have recorded total traded volumes of "
        "46.5 mn, 13.8 mn and 1.2 mn units, respectively. Notably, there were no units of Acorn D-REIT, Acorn I-REIT and ILAM Fahari I-REIT "
        "traded on the Unquoted Securities Platform (USP) in the week to 27th November 2026."]
    # the analyst is told why the issues print 8.2% and 5.3%; Fahari's two ways agree, so nothing is said of it
    assert [n.split("'s YTD")[0] for n in block["notes"]] == ["Rounding: Acorn D-REIT", "Rounding: Acorn I-REIT"]
    assert "would print 8.2% instead of 8.4%" in block["notes"][0] and "would print 5.3% instead of 5.2%" in block["notes"][1]


def test_a_weeks_trades_are_printed_and_added_to_the_last_issues_totals_with_a_flag():
    reits = {**_prices_of_27_november(), "as_of": "2026-10-30", "prior_as_of": "2026-10-16"}   # NSE's volumes of 30 October 2026
    for row, units in zip(reits["rows"], (49_228.0, 425_844.0, 0.0)):
        row["volume"] = units
    totals = review_run.printed_totals(_issue("16th October 2026", "13.7", "46.0", "1.2"))
    block = review_run.reits_prices_block(reits, date(2026, 10, 30), totals)
    assert block["body_md"].split("\n\n")[-1] == (
        "In terms of cumulative trading activity, Acorn I-REIT, Acorn D-REIT and ILAM Fahari I-REIT have recorded total traded volumes of "
        "46.4 mn, 13.7 mn and 1.2 mn units, respectively. The volumes traded during the week for Acorn D-REIT and Acorn I-REIT came in at "
        "49,228 and 425,844 units, respectively, with no trades recorded for ILAM Fahari I-REIT.")
    assert {f["key"] for f in block["figures"] if f.get("flag")} == {"acorn_d_units_to_date", "acorn_i_units_to_date"}


def test_totals_are_left_out_rather_than_guessed():
    reits = _prices_of_27_november()
    stale = review_run.printed_totals(_issue("16th October 2026", "13.7", "46.0", "1.2"))      # a summary in between was not read
    for totals in (None, stale):
        block = review_run.reits_prices_block(reits, date(2026, 11, 27), totals)
        assert "cumulative" not in block["body_md"] and "traded on the Unquoted Securities Platform (USP) during the week." in block["body_md"]
        assert any(n.startswith("The units traded to date are left out") for n in block["notes"])
    assert review_run.printed_totals(ISSUE) is None and review_run.printed_totals(None) is None


def test_a_fall_and_an_unchanged_price_are_worded_as_such():
    reits = _prices_of_27_november()
    reits["rows"][1].update(ytd_base_price=25.0, year_ago_price=24.44)
    second = review_run.reits_prices_block(reits)["body_md"].split("\n\n")[1]
    assert second.startswith("Acorn I-REIT's unit price decreased by 2.2% YTD to Kshs 24.4")
    assert "On a y/y basis, the unit price was unchanged from Kshs 24.44 recorded on" in second


def test_the_new_figures_are_worked_out_again_by_the_checker():
    sh.confirm_snips()
    review = build_real_estate_review(provider=sh.FakeNarrativeProvider(), today=date(2026, 12, 11), fetch_reits=lambda _d: _prices_of_27_november(),
                                      fetch_previous_issue=lambda _d: LAST)
    figures = [i for i in review.review_items if i.kind == COMPUTED_FIGURE and "REIT" in i.ref]
    assert len(figures) >= 21 and all(i.status == CLEAN for i in figures)


def test_a_sector_with_only_an_article_link_is_drafted():
    label = review_run.snips.LABELS["land"]
    review_run.source_store.from_paste("https://example.com/land-prices", sh.TODAY.isoformat(),
                                       "Land prices in Ruiru rose 5.0% in the year to September.", label, sh.TODAY)
    review = build_real_estate_review(provider=sh.FakeNarrativeProvider(), today=sh.TODAY, fetch_reits=lambda _d: sh.reits(),
                                      fetch_previous_issue=lambda _day: None)
    assert [b["sector"] for b in review.section["blocks"] if b["id"] == "sector_land"] == ["land"]
    assert "sector_residential" not in [b["id"] for b in review.section["blocks"]]   # no snip and no link: left out


def test_no_snips_and_no_ibuka_summary_flags_no_sector_and_keeps_the_reits_heading():
    review = build_real_estate_review(provider=sh.FakeNarrativeProvider(), today=sh.TODAY, fetch_previous_issue=lambda _day: None,
                                      fetch_reits=lambda d: review_run.fetcher.missing_reits(d))
    assert [b["id"] for b in review.section["blocks"]] == ["reits_prices", "standing", "outlook_reits"]
    review.report_type, review.period = "weekly", PERIOD
    buf = io.BytesIO()
    export.build_weekly_document([(BY_SLUG["real_estate"], review)], PERIOD).save(buf)
    assert any(p.style.name == "Heading 2" and "REITs" in p.text for p in Document(io.BytesIO(buf.getvalue())).paragraphs)


def test_when_nse_skips_weeks_the_newest_summary_is_used_with_its_date_and_a_warning():
    from datetime import timedelta
    old = sh.TODAY - timedelta(days=21 + (sh.TODAY.weekday() - 4) % 7)   # a Friday three weeks or more back
    pdf = (Path(__file__).parent / "fixtures" / "sources" / "ibuka_2026-09-25.pdf").read_bytes()

    def get(url):
        if url == review_run.fetcher.ibuka_url(old):
            return pdf
        raise review_run.fetcher.NotFound(url)

    out = review_run.fetcher.fetch_reits(sh.TODAY, get=get)
    assert not out.get("missing") and all(r["price"] for r in out["rows"])
    assert f"since {old.isoformat()}" in out["warnings"][0]


def test_the_standing_text_is_found_however_its_lead_in_is_worded():
    got = review_run.standing_text(["Fahari closed at Kshs 13.8.",
                                    "Despite the gains, the market is constrained by several challenges, including:",
                                    "Insufficient understanding,", "Lengthy approvals.", "We expect the sector to remain resilient."])
    assert got.split("\n") == ["Despite the gains, the market is constrained by several challenges, including:",
                               "i. Insufficient understanding,", "ii. Lengthy approvals."]
    got = review_run.standing_text(["Prices rose. REITs offer various benefits. Additional general challenges include:", "A,"])
    assert got.startswith("REITs offer various benefits") and got.endswith("i. A,")


def test_the_outlook_is_suggested_from_the_weeks_stories_and_the_reits_that_are_up():
    block = review_run.outlook_block(["A hotel opens.", "A road is funded"], {"rows": [
        {"name": "Acorn D-REIT", "price": 29.65, "ytd_base_price": 27.40}, {"name": "ILAM Fahari I-REIT", "price": 10.0, "ytd_base_price": 11.0}]})
    assert block["body_md"] == ("We expect Kenya's Real Estate sector to remain resilient, supported by: i) A hotel opens, "
                                "ii) A road is funded, and iii) the improved YTD performance of Acorn D-REIT, whose unit prices "
                                "increased by 8.2%.")
    assert block["role"] == "suggested"
    assert review_run.outlook_block([], {"rows": []})["role"] == "analyst"   # nothing to build it from
