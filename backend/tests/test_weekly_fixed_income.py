"""The weekly Fixed Income section and the checking policy behind computed paragraphs.

The golden figures are the "during the week" figures the Q3'2026 review printed for the
week ending Friday 2 October 2026 (cytonnreport.com issue 892).  Those that come from
public sources (the CBK Weekly Bulletin of 2 October 2026, CBK's auction results and daily
rates) are asserted here from the committed fixtures.  Those that need the fixed income
workbook are asserted in the tests that read the real, confidential sample and skip
without it.
"""

import hashlib
import json
from collections import Counter
from datetime import date, timedelta

import pytest

from cytonn_weekly.review.figures import MISMATCH, MISSING, SOURCES_DISAGREE, UNSOURCED
from cytonn_weekly.common import computed
from cytonn_weekly.common.computed import ANALYST, BPS, OCR, PLAIN, PLAIN_PCT, POINTS, SOURCE, a_figure, an_input
from cytonn_weekly.review.checks import check_table_block
from cytonn_weekly.common.formatting import MULTIPLE, PCT
from cytonn_weekly.review.blocks import build_review, check_section, numbered, table_block
from cytonn_weekly.common.run_events import EventLog
from cytonn_weekly.equities import weekly as eqw
from cytonn_weekly.fixed_income import cbk_auctions
from cytonn_weekly.fixed_income import weekly as fiw
from cytonn_weekly.weekly import cbk_bulletin, inputs, previous_issue
from cytonn_weekly.weekly.week import Week
from tests import previous_issue_fixture as fx
from tests import weekly_helpers as wh
from tests.weekly_helpers import text_pdfs  # noqa: F401 - a fixture


@pytest.fixture(scope="module", autouse=True)
def _workbook_borrowing():
    """Written against the workbook borrowing comparison, which is off by default (net_borrowing.WORKBOOK_BORROWING)."""
    from cytonn_weekly.fixed_income import net_borrowing

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(net_borrowing, "WORKBOOK_BORROWING", True)
        yield

WEEK = wh.WEEK
BULLETIN = (wh.FIXTURES / "cbk_weekly_bulletin_2026-10-02.pdf").read_bytes()
RATES = {date.fromisoformat(d): v for d, v in
         json.loads((wh.FIXTURES / "cbk_usd_rates_captured_2026-10-09.json").read_text())["rates"].items()}
TBONDS = json.loads((wh.FIXTURES / "cbk_tbond_results_value_2026-10-05_captured_2026-10-09.json").read_text())

PREVIOUS_FI = """
<p><strong>Kenya Shilling:</strong></p>
<p>During the week, the Kenya Shilling was stable.</p>
<p>The shilling is however expected to remain under pressure in 2026 as a result of:</p>
<ul><li>An ever-present current account deficit, and,</li><li>The need for government debt servicing.</li></ul>
<p>Kenya's forex reserves decreased by 0.3% during the week.</p>
<p><strong>Weekly Highlights</strong></p>
<p>Rates in the fixed income market have declined MTD. Inflation stood at 6.6%, within the target range of 2.5%-7.5%. The
government is 235.8% ahead of its prorated net domestic borrowing target of Kshs 224.8 bn, having a net borrowing position of
Kshs 530.0mn (inclusive of T-bills). We expect investors to prefer short to medium-term papers.</p>
"""
PREVIOUS_EQ = "<p>Market Performance:</p><p>We maintain a cautiously optimistic short-term outlook.</p>"
ISSUE = previous_issue.Issue(891, date(2026, 9, 27), {
    "fixed-income": {"name": "Fixed Income", "body": PREVIOUS_FI, "summary": ""},
    "equities": {"name": "Equities", "body": PREVIOUS_EQ, "summary": ""},
})


def no_releases(start, end, folder):
    """CBK's result files are not fetched: the borrowing log is then the typed one, else the workbook's (the fallback).
    The log built from CBK's results is tested in test_net_borrowing.py."""
    raise LookupError("CBK's results are not fetched in this test")


NO_PROSPECTUSES = {"listing_url": "https://www.centralbank.go.ke/bills-bonds/treasury-bonds/", "prospectuses": [], "unread": []}
NO_MPC = {"release": None, "previous": None, "unread": []}


def fetchers(**over):
    base = dict(usd_rates=lambda: RATES, bulletin=lambda day: (_ for _ in ()).throw(LookupError("no bulletin")),
                tbonds=lambda start, end: TBONDS, previous_issue=lambda day, ref: ISSUE, releases=no_releases,
                cpi=lambda month: (_ for _ in ()).throw(LookupError("KNBS's CPI is not fetched in this test")),
                prospectuses=lambda start, end: NO_PROSPECTUSES, brent=lambda friday: None, fuel=wh.no_fuel, mpc=lambda start, end: NO_MPC,
                tbond_history=lambda start, end, folder: {"auctions": []})
    return fiw.Fetchers(**{**base, **over})


def build(root, **over):
    return fiw.build_fixed_income_review(WEEK.ending, inputs=inputs.WeeklyInputs(WEEK, root), fetchers=over.pop("fetchers", fetchers()),
                                         draft=wh.no_draft, **over)


@pytest.fixture
def root(tmp_path):
    """The week's inputs: the real (public) bulletin and a synthetic fixed income workbook."""
    inputs.store(WEEK, "cbk_bulletin", BULLETIN, "bulletin.pdf", tmp_path)
    inputs.store(WEEK, "fi_workbook", wh.fi_workbook_bytes(), "FI.xlsx", tmp_path)
    return tmp_path


def blocks(review):
    return {b["id"]: b for b in review.section["blocks"]}


def figures(block):
    return {f["key"]: f["display"] for f in block["figures"]}


def items(review, prefix):
    return [i for i in review.review_items if i.ref.startswith(prefix)]


# ---------------------------------------------------------------------------
# Computed figures: the expressions, the display, the policy
# ---------------------------------------------------------------------------

def test_expressions_are_worked_out_exactly():
    inputs_ = {"a": {"value": 399.0}, "b": 400.0}
    assert computed.evaluate(computed.pct_change("a", "b"), inputs_) == computed.Decimal("-0.25")
    assert computed.evaluate(["mean", "a", "b", 401], inputs_) == 400
    assert computed.evaluate(["sum", ["div", "a", 3], ["mul", "b", 2], ["neg", ["abs", -1]]], inputs_) == 932
    assert computed.evaluate(computed.ratio_pct("a", "b"), inputs_) == computed.Decimal("99.75")
    for bad in (["div", "a", 0], ["pow", "a", 2], "missing", ["add", "a"], [], True):
        with pytest.raises(computed.ComputeError):
            computed.evaluate(bad, inputs_)


def test_a_sentence_prints_the_size_of_a_move_and_a_table_prints_its_sign():
    assert computed.show(-0.87, BPS, 1) == "0.9 bps" and computed.show(-0.04, BPS, 2) == "0.04 bps"
    assert computed.show(170.4167, PLAIN_PCT, 1) == "170.4%" and computed.show(-34.356, PLAIN_PCT, 1) == "34.4%"
    assert computed.show(3053.1346, PLAIN, 1) == "3,053.1" and computed.show(1.0239, POINTS, 1) == "1.0% points"
    assert computed.show(-0.25, PCT, 1) == "(0.3%)" and computed.show(0.9525, MULTIPLE, 1) == "1.0x"   # half up, never half to even


def _block(fig, body=None):
    return {"kind": "computed", "id": "b", "title": "Block", "body_md": body if body is not None else f"It was {fig['display']}.",
            "figures": [fig], "sources": [], "notes": []}


def test_two_readings_that_print_the_same_figure_are_not_a_disagreement():
    def fig(second):
        return a_figure("rate", "Average rate", PLAIN_PCT, 1, {"x": an_input(8.7545, ANALYST, "the form", second=second, decimals=2)}, ["add", "x", 0])
    same = fig({"value": 8.7585, "source": "the workbook", "origin": SOURCE})
    assert SOURCES_DISAGREE not in [f.kind for f in computed.check_figure_record(_block(same), same)[0]]
    differ = fig({"value": 8.9, "source": "the workbook", "origin": SOURCE})
    assert SOURCES_DISAGREE in [f.kind for f in computed.check_figure_record(_block(differ), differ)[0]]


def test_a_figure_from_published_inputs_is_clean_and_is_worked_out_again():
    fig = a_figure("sub", "Subscription", PLAIN_PCT, 1, {"bids": an_input(47716.68, SOURCE, "CBK"), "offered": an_input(28000, SOURCE, "CBK")},
                   computed.ratio_pct("bids", "offered"))
    assert fig["display"] == "170.4%"
    assert computed.check_figure_record(_block(fig), fig) == ([], "")
    tampered = {**fig, "display": "170.5%"}
    flags, _ = computed.check_figure_record(_block(tampered), tampered)
    assert [f.kind for f in flags] == [MISMATCH] and "170.4 worked out from its inputs" in flags[0].message
    flags, _ = computed.check_figure_record(_block(fig, body="The sentence leaves the figure out."), fig)
    assert [f.kind for f in flags] == [MISSING] and "does not appear in the paragraph" in flags[0].message


def test_a_figure_that_rests_on_a_typed_cell_is_never_clean():
    typed = an_input(9.0, ANALYST, "analyst input from Fixed income workbook 'Money Market Performance'!C6")
    fig = a_figure("placements", "Placements", PLAIN_PCT, 1, {"placements": typed})
    flags, note = computed.check_figure_record(_block(fig), fig)
    assert flags == [] and note.startswith("Not auto-verified: placements (9.0) is an analyst input from Fixed income workbook")
    review = build_review({"section": "x", "blocks": numbered([_block(fig)])}, check_section({"blocks": [_block(fig)]}))
    assert [(i.kind, i.status) for i in review.review_items] == [("computed_figure", "not_auto_verified")]
    # ...even when the arithmetic on it is exact: a figure worked out from a typed cell is not auto-verified either
    derived = a_figure("x", "Twice", PLAIN, 1, {"placements": typed}, ["mul", "placements", 2])
    assert computed.check_figure_record(_block(derived), derived)[1].startswith("Not auto-verified")
    # A published source agreeing with the typed cell does verify it.
    confirmed = a_figure("r", "Rate", PLAIN, 2, {"r": an_input(129.76, ANALYST, "analyst input", decimals=2,
                                                                 second={"value": 129.76, "source": "CBK", "origin": SOURCE})})
    assert computed.check_figure_record(_block(confirmed), confirmed) == ([], "")


def test_an_ocr_figure_needs_a_second_source():
    alone = a_figure("nse10", "NSE 10", PLAIN, 2, {"level": an_input(2750.05, OCR, "NSE daily price list")})
    flags, _ = computed.check_figure_record(_block(alone), alone)
    assert [f.kind for f in flags] == [UNSOURCED] and "read by OCR" in flags[0].message and "no second source" in flags[0].message
    differs = a_figure("nse10", "NSE 10", PLAIN, 2, {"level": an_input(2750.05, OCR, "NSE daily price list", decimals=2,
                                                                        second={"value": 2750.50, "source": "workbook", "origin": ANALYST})})
    flags, _ = computed.check_figure_record(_block(differs), differs)
    assert [f.kind for f in flags] == [SOURCES_DISAGREE]
    typed_agrees = a_figure("nse10", "NSE 10", PLAIN, 2, {"level": an_input(2750.05, OCR, "NSE daily price list", decimals=2,
                                                                             second={"value": 2750.05, "source": "the workbook", "origin": ANALYST})})
    flags, note = computed.check_figure_record(_block(typed_agrees), typed_agrees)
    assert flags == [] and "no published second source" in note    # agreed by a typed value only: not auto-verified
    published = a_figure("nasi", "NASI", PLAIN, 2, {"level": an_input(247.32, OCR, "NSE daily price list", decimals=2,
                                                                       second={"value": 247.32, "source": "KCB", "origin": SOURCE})})
    assert computed.check_figure_record(_block(published), published) == ([], "")
    # a second reading of the figure itself (afx's own week-on-week change) confirms an OCR'd input too
    with_afx = {**alone, "second": {"value": 2750.05, "source": "afx.kwayisi.org", "decimals": 2}}
    assert computed.check_figure_record(_block(with_afx), with_afx) == ([], "")
    with_other = {**alone, "second": {"value": 2760.0, "source": "afx.kwayisi.org", "decimals": 2}}
    assert SOURCES_DISAGREE in [f.kind for f in computed.check_figure_record(_block(with_other), with_other)[0]]


def test_a_builders_own_flag_and_carried_text_are_always_flagged():
    fig = a_figure("placements", "Placements", PLAIN_PCT, 1, {"p": an_input(9.0, ANALYST, "analyst input")})
    fig["flag"] = "its source is unconfirmed"
    flags, _ = computed.check_figure_record(_block(fig), fig)
    assert [f.kind for f in flags] == [UNSOURCED] and flags[0].message == "Placements: its source is unconfirmed"
    carried = computed.carried_block("outlook", "Outlook", "Old text.", {"issue_id": 891, "url": "u", "published": "2026-09-27"})
    content = {"section": "x", "blocks": numbered([carried])}
    review = build_review(content, check_section(content))
    item = review.review_items[0]
    assert (item.kind, item.status, item.ref) == ("carried_text", "flagged", "Outlook (carried forward)")
    assert item.detail[0].message.startswith("carried forward, edit before approving: this text is copied from issue 891")
    assert review.is_approvable


def test_a_table_row_can_be_analyst_input_and_a_derived_column_is_worked_out_again():
    columns = [{"key": "name", "label": "Name", "fmt": "text"}, {"key": "price", "label": "Price", "fmt": "price", "decimals": 1},
               {"key": "last", "label": "Last", "fmt": "price", "decimals": 1},
               {"key": "wow", "label": "w/w", "fmt": PCT, "decimals": 1, "expr": computed.pct_change("price", "last")}]
    rows = [{"name": "A", "price": 399.0, "last": 400.0, "wow": -0.25}, {"name": "B", "price": 110.0, "last": 100.0, "wow": 10.0}]
    block = table_block("t", "T", columns, rows, "name", "name", {"name": "workbook", "url": None, "as_of": None})
    assert block["rows"][0]["wow"] == "(0.3%)" and check_table_block(block).flags == []
    block["row_origin"] = ANALYST
    content = {"section": "x", "blocks": numbered([block])}
    review = build_review(content, check_section(content))
    assert [i.status for i in review.review_items] == ["not_auto_verified", "not_auto_verified"]
    wrong = table_block("t", "T", columns, [{**rows[1], "wow": 12.0}], "name", "name", {"name": "w", "url": None, "as_of": None})
    flags = check_table_block(wrong).flags
    assert [f.kind for f in flags] == [MISMATCH] and "10.0 worked out from the row's inputs" in flags[0].message
    # a second source that disagrees is a "sources disagree" flag on that cell
    block["second_sources"] = [{"row": "B", "column": "price", "source": "CBK", "value": 111.0}]
    report = check_section({"blocks": [block]})
    assert [(f.kind, f.subject) for f in report.flags] == [(SOURCES_DISAGREE, "t/B")]


# ---------------------------------------------------------------------------
# The section: public golden figures (week ending 2 October 2026)
# ---------------------------------------------------------------------------

def test_the_section_is_in_the_real_issues_order(root):
    review = build(root)
    ids = [b["id"] for b in review.section["blocks"]]
    assert ids == ["tbills", "tbonds", "bidding_range", "money_market", "mmf_table", "liquidity", "eurobonds", "eurobonds_issues",
                   "eurobonds_table", "shilling", "shilling_support", "shilling_pressure", "inflation_projection", "outlook", "borrowing"]
    assert review.section["section"] == "fixed_income" and review.section["week_ending"] == "2026-10-02"
    assert len(review.section["chart_notes"]) == 6 and review.section["chart_reference"] == "Cytonn Weekly #38.2026"
    assert review.section["shortfall"] == fiw.N_HIGHLIGHTS   # no highlight was found (drafting is stubbed out here)


def test_tbills_reproduce_the_published_week(root):
    b = blocks(build(root))["tbills"]
    f = figures(b)
    assert (f["subscription"], f["prev_subscription"], f["acceptance"]) == ("170.4%", "149.0%", "86.3%")
    assert (f["bids_bn"], f["accepted_bn"], f["bids_91_bn"], f["offered_91_bn"]) == ("47.7", "41.2", "18.0", "8.0")
    assert (f["subscription_91"], f["subscription_182"], f["subscription_364"]) == ("224.8%", "191.5%", "105.9%")
    assert (f["prev_subscription_91"], f["prev_subscription_182"], f["prev_subscription_364"]) == ("221.7%", "127.6%", "112.3%")
    assert (f["yield_91"], f["bps_91"], f["prev_yield_91"]) == ("8.77%", "0.9 bps", "8.78%")
    assert (f["yield_182"], f["bps_182"], f["yield_364"], f["bps_364"]) == ("8.89%", "0.9 bps", "9.04%", "0.3 bps")
    assert b["body_md"].startswith("This week, T-bills were oversubscribed, with the overall subscription rate increasing to "
                                   "170.4%, higher than the subscription rate of 149.0% recorded the previous week.")
    assert ("The yields on the government papers declined, with the yield on the 91-day paper decreasing the most by 0.9 bps to "
            "8.77% from 8.78% recorded the previous week, while the yields on the 182-day and 364-day papers decreased by 0.9 bps "
            "and 0.3 bps to 8.89% and 9.04%, respectively, from 8.90% and 9.04% recorded the previous week.") in b["body_md"]
    assert "The government accepted a total of Kshs 41.2 bn worth of bids out of Kshs 47.7 bn bids received" in b["body_md"]


def _yield_inputs(now, was):
    out = {}
    for n, a, b in zip(("91", "182", "364"), now, was):
        out[f"rate_{n}"] = an_input(a, SOURCE, "test", decimals=2)
        out[f"prev_rate_{n}"] = an_input(b, SOURCE, "test", decimals=2)
    return out


def test_yields_are_worded_as_issue_46_prints_them_when_all_three_papers_fall():
    figs = fiw.Figures()
    text = fiw._yields_sentence(figs, _yield_inputs((8.74, 8.83, 8.99), (8.743, 8.8391, 9.0060)))
    assert text == ("The yields on the government papers declined, with the yield on the 364-day paper decreasing the most by "
                    "1.6 bps to 8.99% from 9.01% recorded the previous week, while the yields on the 182-day and 91-day papers "
                    "decreased by 0.9 bps and 0.3 bps to 8.83% and 8.74%, respectively, from 8.84% and 8.74% recorded the previous week.")


def test_yields_keep_the_paper_by_paper_wording_when_the_papers_did_not_move_together():
    figs = fiw.Figures()
    text = fiw._yields_sentence(figs, _yield_inputs((8.80, 8.83, 8.99), (8.70, 8.8391, 9.0060)))
    assert text.startswith("On yields, ") and "increased by 10.0 bps" in text


def test_money_market_yields_name_the_364_and_91_day_papers_as_issue_46_prints_them():
    figs = fiw.Figures()
    text = fiw._mm_yields_sentence(figs, _yield_inputs((8.74, 8.83, 8.99), (8.743, 8.8391, 9.0060)))
    assert text == ("The yields on the government papers declined, with the yield on the 364-day paper decreasing the most by "
                    "1.6 bps to 8.99% from 9.01% recorded the previous week, while the yields on the 91-day papers decreased by "
                    "0.3 bps to remain relatively unchanged from the 8.74% recorded the previous week.")


def _auction_on(week, bids, offered=100.0):
    day = week.value_date_window[0].isoformat()
    return {"value_date": day, "error": None,
            "rows": [{"tenor": t, "bids_kes_bn": bids / 3, "offered_kes_bn": offered / 3, "error": None} for t in fiw.TENORS]}


def test_oversubscribed_weeks_counts_back_to_the_first_week_that_was_not():
    weeks = [WEEK, WEEK.previous, WEEK.previous.previous, WEEK.previous.previous.previous]
    fetched = {"auctions": [_auction_on(weeks[0], 150), _auction_on(weeks[1], 250), _auction_on(weeks[2], 120),
                            _auction_on(weeks[3], 90)]}
    count, how = fiw.oversubscribed_weeks(fetched, WEEK)
    assert count == 3 and how.endswith(": 90.0%")


def test_oversubscribed_weeks_is_not_stated_when_a_week_cannot_be_read_before_the_break():
    fetched = {"auctions": [_auction_on(WEEK, 150), _auction_on(WEEK.previous.previous, 90)]}
    count, how = fiw.oversubscribed_weeks(fetched, WEEK)
    assert count is None and WEEK.previous.ending.isoformat() in how
    assert fiw.oversubscribed_weeks(None, WEEK)[0] is None


def test_the_tbill_opening_names_the_consecutive_week_as_issue_46_does():
    inputs = _yield_inputs((8.74, 8.83, 8.99), (8.743, 8.8391, 9.0060))
    for n, bids, offered in (("91", 22700, 8000), ("182", 11000, 12400), ("364", 10400, 8300)):
        inputs[f"bids_{n}"] = an_input(bids, SOURCE, "test", decimals=0)
        inputs[f"offered_{n}"] = an_input(offered, SOURCE, "test", decimals=0)
        inputs[f"prev_bids_{n}"] = an_input(bids / 2, SOURCE, "test", decimals=0)
        inputs[f"prev_offered_{n}"] = an_input(offered, SOURCE, "test", decimals=0)
        inputs[f"accepted_{n}"] = an_input(bids / 2, SOURCE, "test", decimals=0)
    block = fiw.tbills_block(inputs, object(), 16)
    assert block["body_md"].startswith("This week, T-bills were oversubscribed for the sixteenth consecutive week, with the overall")
    assert "consecutive week" not in fiw.tbills_block(inputs, object(), 1)["body_md"]


def test_tbonds_reproduce_cbks_results_for_the_week(root):
    b = blocks(build(root))["tbonds"]
    f = figures(b)
    assert (f["subscription"], f["bids_bn"], f["offered_bn"], f["accepted_bn"], f["acceptance"]) == (
        "161.1%", "80.6", "50.0", "57.5", "71.4%")
    assert (f["yield_0"], f["yield_1"], f["tenor_0"], f["tenor_1"], f["coupon_0"], f["coupon_1"]) == (
        "12.7%", "13.6%", "7.8", "12.5", "12.3%", "12.9%")
    assert "released the auction results for the re-opened treasury bonds FXD3/2019/015 and FXD1/2019/020" in b["body_md"]
    assert ("FXD3/2019/015 and FXD1/2019/020 with tenors to maturity of 7.8 years and 12.5 years respectively and fixed "
            "coupon rates of 12.3% and 12.9% respectively. The bonds were oversubscribed") in b["body_md"]
    assert "The weighted average yield for the accepted bids for FXD3/2019/015 and FXD1/2019/020 came in at 12.7% and 13.6% respectively" in b["body_md"]
    assert "FXD3/2019/015" in b["body_md"] and "FXD1/2019/020" in b["body_md"] and "FXD1/2018/015" not in b["body_md"]  # the switch is not a primary auction


def test_the_bonds_get_real_returns_and_tax_equivalent_yields_as_issue_46_words_them(root):
    b = blocks(build(root, fetchers=fetchers(cpi=_cpi_fetcher({"2026-09": 7.3, "2026-08": 7.1}))))["tbonds"]
    f = figures(b)
    assert (f["bond_inflation"], f["real_return_0"], f["real_return_1"]) == ("7.3%", "5.4%", "6.3%")
    assert ("With the inflation rate at 7.3% as of September 2026, the real returns of FXD3/2019/015 and FXD1/2019/020 are "
            "5.4% and 6.3% respectively.") in b["body_md"]
    assert (f["wht_long"], f["wht_short"], f["tax_equivalent_0"], f["tax_equivalent_1"]) == ("10.0%", "15.0%", "13.5%", "14.4%")
    assert ("Given the 10.0% withholding tax on the bonds, the tax equivalent yields for shorter term bonds with 15.0% "
            "withholding tax are 13.5% for FXD3/2019/015 and 14.4% for FXD1/2019/020.") in b["body_md"]


def _earlier_auction(value_date, bond, rate, life):
    return {"kind": "primary", "value_date": value_date, "error": None, "url": "https://cbk.test/x.pdf",
            "rows": [{"issue": bond, "avg_rate_pct": rate, "years_to_maturity": life, "error": None}]}


def test_last_reopening_takes_the_newest_earlier_reopening_and_skips_original_issues():
    history = {"auctions": [_earlier_auction("2026-10-05", "SDB1/2011/030", 13.7, 15.2),
                            _earlier_auction("2026-07-13", "SDB1/2011/030", 13.2, 15.4),
                            _earlier_auction("2026-09-14", "SDB1/2011/030", 12.0, None),
                            _earlier_auction("2026-11-02", "SDB1/2011/030", 14.0, 15.1)]}
    found = fiw.last_reopening(history, "SDB1/2011/030", "2026-11-02")
    assert found["value_date"] == "2026-10-05" and found["rate"] == 13.7
    assert fiw.last_reopening(history, "FXD1/2019/020", "2026-11-02") is None
    assert fiw.last_reopening(None, "SDB1/2011/030", "2026-11-02") is None


def test_the_reopened_bonds_get_the_notably_line_against_their_last_reopening(root):
    first = min((a for a in TBONDS["auctions"] if a["kind"] == "primary"), key=lambda a: a["value_date"])
    bond = first["rows"][0]["issue"]
    prev = round(first["rows"][0]["avg_rate_pct"] + 0.5, 2)
    history = {"auctions": [_earlier_auction("2026-08-10", bond, prev, 9.0)]}
    b = blocks(build(root, fetchers=fetchers(tbond_history=lambda start, end, folder: history)))["tbonds"]
    f = figures(b)
    assert "last_reopening_0" in f and f["last_reopening_0"] == f"{fiw.round_half_up(prev, 1):.1f}%"
    assert f"at the last reopening in August 2026." in b["body_md"]
    assert f"Notably, the {f['yield_0']} yield on the {bond} was lower than the {f['last_reopening_0']}" in b["body_md"]


def test_the_tax_equivalent_sentence_is_left_out_when_a_bond_is_shorter_than_ten_years_and_real_returns_when_cpi_is_down():
    figs = fiw.Figures()
    figs.add("yield_0", "yield", fiw.PLAIN_PCT, 1, {"rate": fiw.published(12.0, "CBK")})
    assert fiw._bond_return_sentences(figs, [], ["IFB1/2023/006.5"], ["12.0%"], None, False) == []
    assert fiw._original_tenor_years("FXD1/2019/015") == 15.0 and fiw._original_tenor_years("IFB1/2023/006.5") == 6.5


@pytest.mark.parametrize("bps, printed", [("-0.04", "0.04 bps"), ("0.04", "0.04 bps"), ("0.05", "0.1 bps"), ("0.3", "0.3 bps"),
                                          ("-0.34", "0.3 bps"), ("12.26", "12.3 bps"), ("0.049", "0.05 bps"),
                                          ("0.0", None), ("-0.0004", None)])
def test_the_interbank_change_takes_one_decimal_two_when_one_prints_zero_and_none_when_two_do(bps, printed):
    places = fiw.interbank_bps_places(computed.Decimal(bps))
    assert (computed.show(computed.Decimal(bps), BPS, places) if places else None) == printed


NOW_DAYS = ("2026-09-25", "2026-09-28", "2026-09-29", "2026-09-30", "2026-10-01")
LAST_DAYS = ("2026-09-18", "2026-09-21", "2026-09-22", "2026-09-23", "2026-09-24")


@pytest.mark.parametrize("now, last, printed, sentence", [
    ("8.80", "8.70", "10.0 bps", "tightened with the average interbank rate increasing by 10.0 bps to 8.8% from 8.7% recorded the previous week."),
    ("8.7504", "8.7500", "0.04 bps", "tightened with the average interbank rate increasing by 0.04 bps to remain relatively unchanged at 8.8%."),
    ("8.7500", "8.7500", "0.00 bps", "was unchanged with the average interbank rate unchanged at 8.8%."),
])
def test_the_checker_matches_the_interbank_change_at_each_precision(tmp_path, now, last, printed, sentence):
    from cytonn_weekly.weekly import analyst
    inputs.store(WEEK, "cbk_bulletin", BULLETIN, "bulletin.pdf", tmp_path)   # no workbook: the typed rates are the only reading
    text = "\n".join([f"{d} {last}" for d in LAST_DAYS] + [f"{d} {now}" for d in NOW_DAYS])
    analyst.save_form(WEEK, {"tables": {"interbank": {"text": text}}}, tmp_path)
    review = build(tmp_path)
    liquidity = blocks(review)["liquidity"]
    fig = next(f for f in liquidity["figures"] if f["key"] == "rate_bps")
    assert fig["display"] == printed and fig["in_text"] == (printed != "0.00 bps")
    assert sentence in liquidity["body_md"] and ("bps to" in liquidity["body_md"]) == fig["in_text"]
    assert computed.check_figure_record(liquidity, fig)[0] == []
    [item] = [i for i in review.review_items if "Average interbank rate change" in i.ref]
    assert item.status == "not_auto_verified"     # typed rates: never clean, and no mismatch at either precision


def test_liquidity_volumes_eurobonds_shilling_and_reserves_reproduce_the_published_week(root):
    by = blocks(build(root))
    liquidity = figures(by["liquidity"])
    assert (liquidity["volume_change"], liquidity["volume_bn"], liquidity["prev_volume_bn"]) == ("34.4%", "9.5", "14.5")
    assert "volumes traded decreased by 34.4% to Kshs 9.5 bn from Kshs 14.5 bn" in by["liquidity"]["body_md"]
    euro = figures(by["eurobonds"])
    assert (euro["biggest_bps"], euro["biggest_yield"], euro["biggest_previous"]) == ("75.6 bps", "7.6%", "6.9%")
    assert "the yield on the 10-year Eurobond issued in 2018, increasing the most by 75.6 bps to 7.6% from 6.9%" in by["eurobonds"]["body_md"]
    table = {r["label"]: [r[k] for k in ("2018_10y", "2018_30y", "2019_12y", "2021_13y", "2024_7y")] for r in by["eurobonds_table"]["rows"]}
    assert table["24-Sep-26"] == ["6.9%", "9.4%", "8.0%", "8.5%", "7.8%"]
    assert table["25-Sep-26"] == ["7.1%", "9.5%", "8.2%", "8.7%", "7.9%"]
    assert table["28-Sep-26"] == ["7.4%", "9.6%", "8.5%", "9.0%", "8.1%"]
    assert table["29-Sep-26"] == ["7.3%", "9.6%", "8.4%", "8.8%", "8.0%"]
    assert table["30-Sep-26"] == ["7.3%", "9.5%", "8.4%", "8.9%", "8.0%"]
    assert table["01-Oct-26"] == ["7.6%", "9.8%", "8.8%", "9.2%", "8.3%"]
    assert table["Weekly Change"] == ["0.8%", "0.4%", "0.7%", "0.7%", "0.5%"]   # percentage points
    assert by["eurobonds_table"]["source"]["name"] == "CBK and National Treasury"
    shilling = figures(by["shilling"])
    assert (shilling["week_bps"], shilling["rate"], shilling["previous_rate"]) == ("10.8 bps", "129.8", "129.6")
    assert (shilling["ytd_bps"], shilling["last_year_bps"]) == ("55.0 bps", "22.9 bps")
    assert by["shilling"]["body_md"] == (
        "During the week, the Kenya Shilling depreciated by 10.8 bps against the US Dollar, to Kshs 129.8 from the Kshs 129.6 "
        "recorded the previous week. On a year-to-date basis, the shilling has depreciated by 55.0 bps against "
        "the dollar, as compared to the 22.9 bps appreciation recorded in 2025.")
    support = figures(by["shilling_support"])
    assert (support["reserves"], support["previous_reserves"], support["import_cover"], support["reserves_change"]) == (
        "14.9", "15.0", "6.1", "0.7%")


# The yields at issue in the Eurobond table of the October 2026 Cytonn Monthly, by the report's column head.
MONTHLY_YIELDS_AT_ISSUE = {"2018 10-year issue": "7.3%", "2018 30-year issue": "8.3%", "2019 12-year issue": "7.9%",
                           "2021 13-year issue": "6.2%", "2024 7-year issue": "10.4%"}


def yields_at_issue(review):
    return {r["issue"]: r["yield_at_issue"] for r in blocks(review)["eurobonds_issues"]["rows"]}


def test_each_eurobond_gets_its_own_yield_at_issue(root):
    review = build(root)
    assert yields_at_issue(review) == MONTHLY_YIELDS_AT_ISSUE
    grid = blocks(review)["eurobonds_table"]["export_grid"]
    assert next(r for r in grid if r[0] == "Yields at Issue")[1:] == ["7.3%", "8.3%", "7.9%", "6.2%", "10.4%"]
    assert "eurobond_yield_at_issue" not in blocks(review)


def test_a_maturity_in_the_issue_list_that_differs_from_the_published_one_is_said_and_not_swapped(root, monkeypatch):
    before = {r["issue"]: r["years"] for r in blocks(build(root))["eurobonds_issues"]["rows"]}
    monkeypatch.setitem(fiw.ISSUE_TERMS, (2019, 2032), (1200, date(2030, 5, 22)))
    review = build(root)
    assert {r["issue"]: r["years"] for r in blocks(review)["eurobonds_issues"]["rows"]} == before
    [line] = [w for w in review.section["warnings"] if "2019 12-year issue matures on" in w]
    assert "22/05/2030 in the bonds' published terms" in line and "Check which is right" in line


def test_the_2021_bonds_known_wrong_maturity_in_the_workbook_is_replaced_by_the_published_one(root, monkeypatch):
    review = build(root)      # the synthetic workbook has 23/06/2034, as the team's does
    row = next(r for r in blocks(review)["eurobonds_issues"]["rows"] if r["issue"] == "2021 13-year issue")
    assert row["years"] == "7.3"      # 23/01/2034; June would print 7.7
    grid = blocks(review)["eurobonds_table"]["export_grid"]
    assert "7.3" in next(r for r in grid if r[0] == "Years to Maturity")
    [line] = [w for w in review.section["warnings"] if "2021 13-year issue maturing on" in w]
    assert "23/06/2034" in line and "The table uses 23/01/2034" in line
    monkeypatch.setitem(fiw.WRONG_MATURITIES, (2021, 2034), date(2034, 6, 24))      # any other date is printed as the analysts give it
    other = build(root)
    assert next(r for r in blocks(other)["eurobonds_issues"]["rows"] if r["issue"] == "2021 13-year issue")["years"] == "7.7"
    assert any("Check which is right" in w for w in other.section["warnings"])


def test_the_yield_at_issue_follows_the_bond_when_columns_move_or_are_renamed(root, monkeypatch):
    from cytonn_weekly.weekly import fi_workbook
    specs = {s[0]: s for s in fi_workbook.EUROBOND_ISSUES}
    # The 2021 issue renamed as the workbook heads it ("12-yr"), the order reversed, and a column inserted
    # (read from the 2024 issue's workbook column, so the synthetic workbook has it).
    renamed = ("2021_12y", ("2021", "12-year issue")) + specs["2021_13y"][2:]
    inserted = ("2025_11y", ("2025", "11-year issue")) + specs["2024_7y"][2:5] + (2036,) + specs["2024_7y"][6:]
    order = (specs["2024_7y"], inserted, renamed, specs["2019_12y"], specs["2018_30y"], specs["2018_10y"])
    monkeypatch.setattr(fi_workbook, "EUROBOND_ISSUES", order)
    monkeypatch.setitem(fiw.EUROBOND_NAMES, "2021_12y", "12-year Eurobond issued in 2021")
    monkeypatch.setitem(fiw.EUROBOND_NAMES, "2025_11y", "11-year Eurobond issued in 2025")
    review = build(root)
    by, got = blocks(review), yields_at_issue(review)
    assert got == {"2024 7-year issue": "10.4%", "2025 11-year issue": "-", "2021 12-year issue": "6.2%",
                   "2019 12-year issue": "7.9%", "2018 30-year issue": "8.3%", "2018 10-year issue": "7.3%"}
    missing = by["eurobond_yield_at_issue"]
    assert missing["kind"] == "unavailable" and "2025 11-year issue" in missing["reason"]


def test_a_bond_with_no_stored_yield_at_issue_is_unavailable_and_named(root, monkeypatch):
    monkeypatch.delitem(fiw.YIELDS_AT_ISSUE, (2019, 2032), raising=False)
    review = build(root)
    got = yields_at_issue(review)
    assert got["2019 12-year issue"] == "-"      # never a neighbour's value
    assert {k: v for k, v in got.items() if k != "2019 12-year issue"} == {
        k: v for k, v in MONTHLY_YIELDS_AT_ISSUE.items() if k != "2019 12-year issue"}
    missing = blocks(review)["eurobond_yield_at_issue"]
    assert missing["kind"] == "unavailable" and "2019 12-year issue" in missing["reason"]
    assert "2021" not in missing["reason"] and "2018" not in missing["reason"]
    [item] = items(review, "Kenya Eurobonds: yield at issue")
    assert item.status == "flagged"


def test_published_figures_are_clean_and_typed_ones_are_analyst_input(root):
    review = build(root)
    assert {i.status for i in items(review, "Money Markets, T-Bills Primary Auction:")} == {"clean"}
    assert {i.status for i in items(review, "T-Bonds Primary Market:")} == {"clean"}
    assert {i.status for i in items(review, "Kenya Shilling: Shilling")} == {"clean"}
    table = items(review, "Money Market Fund Yield for Fund Managers")
    assert len(table) == len(wh.FUNDS) and {i.status for i in table} == {"not_auto_verified"}
    assert "typed from Daily Nation e-paper" in table[0].detail and "'Money Market Performance'!S12:U18" in table[0].detail
    top5 = items(review, "Money Market Performance: Average yield of the Top 5")[0]
    assert top5.status == "not_auto_verified" and "(10.72%)" in top5.ref   # the five highest rates of this week's table
    assert items(review, "Cytonn Report: Kenya Eurobonds Performance: 02-Jan-26")[0].status == "not_auto_verified"   # workbook only
    # The bulletin's days are printed from the bulletin; the synthetic workbook's invented yields differ from it, which is
    # exactly a "sources disagree" flag (the real workbook agrees: see the real-sample test below).
    day = items(review, "Cytonn Report: Kenya Eurobonds Performance: 01-Oct-26")[0]
    assert day.status == "flagged" and {f.kind for f in day.detail} == {SOURCES_DISAGREE}
    assert day.detail[0].sources[0]["source"] == "CBK and National Treasury"


def test_what_the_spec_says_to_flag_is_flagged(root):
    review = build(root)
    flagged = {i.ref: i for i in review.review_items if i.status == "flagged"}
    placements = flagged["Money Market Performance: 3-month bank placements (9.5%)"]
    assert "its source is unconfirmed" in placements.detail[0].message
    assert not any(ref.startswith("Net domestic borrowing against the pro-rated target: Pro-rated") for ref in flagged)
    # The yields at issue are the October 2026 Monthly's, per bond: no longer flagged as unconfirmed.
    assert not any("amount issued, years to maturity and yield at issue" in ref for ref in flagged)
    assert any(ref == "T-Bonds: recommended bidding range (the analysts' recommendation) (not available yet)" for ref in flagged)
    assert {"Kenya Shilling: what pressures the shilling (carried forward)", "Rates and outlook (closing paragraph) (carried forward)"} <= set(flagged)
    assert review.is_approvable


def test_the_settled_target_is_not_flagged_and_stays_not_auto_verified(root):
    # The team confirmed the target (Exchequer releases, 2026-11-03): no flag, but a typed figure is never clean.
    review = build(root)
    b = blocks(review)["borrowing"]
    assert not any(f.get("flag") for f in b["figures"] if f["key"] in ("prorated_target", "ratio"))
    for label in ("Pro-rated net domestic borrowing target", "Net borrowing as a share of the pro-rated target"):
        [item] = [i for i in items(review, "Net domestic borrowing against the pro-rated target:") if label in i.ref]
        assert item.status == "not_auto_verified"


def test_the_borrowing_sentence_is_worked_out_and_worded_as_published(root):
    b = blocks(build(root))["borrowing"]
    f = figures(b)
    # synthetic log: 14 Mondays to 5 October, each 30,000 accepted less 20,000 redeemed; target 910.0 over 96 of 364 days
    assert (f["net_borrowing"], f["prorated_target"], f["ratio"]) == ("140.0", "240.0", "58.3%")
    assert b["body_md"] == ("The government is 58.3% ahead of its prorated net domestic borrowing target of Kshs 240.0 bn, having a "
                            "net borrowing position of Kshs 140.0 bn (inclusive of T-bills).")
    assert "ahead of its prorated" in b["body_md"]


def test_text_is_carried_forward_from_the_previous_issue_without_its_borrowing_sentence(root):
    by = blocks(build(root))
    assert by["outlook"]["kind"] == "carried" and by["outlook"]["carried_from"] == {
        "issue_id": 891, "url": "https://cytonnreport.com/api/series/1/research-reports/891", "published": "2026-09-27"}
    assert by["outlook"]["body_md"] == ("Rates in the fixed income market have declined MTD. Inflation stood at 6.6%, within the "
                                        "target range of 2.5%-7.5%. We expect investors to prefer short to medium-term papers.")
    assert by["shilling_pressure"]["body_md"].splitlines() == [
        "The shilling is however expected to remain under pressure in 2026 as a result of:", "",
        "- An ever-present current account deficit, and,", "- The need for government debt servicing."]
    assert fiw.outlook_text(["nothing like it"]) is None and fiw.shilling_pressure_text(["nothing like it"]) is None


def test_the_bidding_range_is_the_analysts_text_or_an_empty_part_never_a_made_up_range(root, text_pdfs):
    empty = blocks(build(root))["bidding_range"]
    assert empty["kind"] == "unavailable" and "the analysts' own call, not a formula" in empty["reason"]
    inputs.store(WEEK, "nse_yield_curve", wh.fake_pdf(wh.yield_curve_text(WEEK.ending)), "curve.pdf", root)
    with_curve = blocks(build(root))["bidding_range"]
    # context only: the curve read at each auctioned bond's remaining tenor (9.0 + 0.1 per year in the synthetic curve)
    assert "Context only, from the NSE yield curve of 2nd October 2026" in with_curve["reason"]
    assert "FXD3/2019/015 (7.8 years): 9.78%" in with_curve["reason"] and "FXD1/2019/020 (12.5 years): 10.25%" in with_curve["reason"]
    inputs.write_notes(WEEK, {"bidding_range": "Our recommended bidding range for FXD1/2019/020 is 12.8% - 13.3%."}, root)
    supplied = blocks(build(root))["bidding_range"]
    inputs.write_notes(WEEK, {"bidding_range": "560000"}, root)   # a slip with no percentage is never printed
    slip = blocks(build(root))["bidding_range"]
    assert slip["kind"] == "unavailable" and "560000" in slip["reason"] and "no percentage" in slip["reason"]
    inputs.write_notes(WEEK, {"bidding_range": "Our recommended bidding range for FXD1/2019/020 is 12.8% - 13.3%."}, root)
    assert supplied["kind"] == "supplied" and supplied["body_md"] == "Our recommended bidding range for FXD1/2019/020 is 12.8% - 13.3%."
    assert supplied["context"].startswith("Context only")
    assert items(build(root), "T-Bonds: recommended bidding range")[0].status == "not_auto_verified"   # carried, never verified


def test_the_bidding_range_shows_the_curve_for_the_bonds_on_sale(root, text_pdfs):
    from cytonn_weekly.fixed_income import tbond_prospectus

    inputs.store(WEEK, "nse_yield_curve", wh.fake_pdf(wh.yield_curve_text(WEEK.ending)), "curve.pdf", root)
    pdf = Path(__file__).parent / "fixtures" / "sources" / "cbk_tbond_prospectus_2027-01-11_fxd1-2019-015_fxd1-2019-020_fxd1-2026-030.pdf"
    on_sale = {**NO_PROSPECTUSES, "prospectuses": [{**tbond_prospectus.parse_prospectus(tbond_prospectus._pdf_text(pdf.read_bytes())), "url": "https://x"}]}
    part = blocks(build(root, fetchers=fetchers(prospectuses=lambda start, end: on_sale)))["bidding_range"]
    assert part["kind"] == "unavailable"
    assert "FXD1/2019/015 (7.0 years): 9.70%" in part["reason"] and "FXD1/2019/020 (12.2 years): 10.22%" in part["reason"]


def test_a_typed_figure_that_disagrees_with_the_published_one_is_a_sources_disagree_flag(tmp_path):
    inputs.store(WEEK, "cbk_bulletin", BULLETIN, "b.pdf", tmp_path)
    book = wh.fi_workbook_bytes()
    # the same workbook with one typed T-bill figure changed: 91-day bids 17,983.23 -> 18,983.23
    import io

    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(book))
    wb["Treasury Bills "]["AA383"] = 18983.23
    out = io.BytesIO()
    wb.save(out)
    inputs.store(WEEK, "fi_workbook", out.getvalue(), "FI.xlsx", tmp_path)
    review = build(tmp_path)
    disagreeing = [i for i in items(review, "Money Markets, T-Bills Primary Auction:") if i.status == "flagged"]
    assert disagreeing and all(f.kind == SOURCES_DISAGREE for i in disagreeing for f in i.detail)
    assert "17983.23 in CBK Weekly Bulletin, Table 4 but 18983.23 in analyst input from Fixed income workbook 'Treasury Bills '!AA383" \
        in disagreeing[0].detail[0].message
    assert figures(blocks(review)["tbills"])["subscription"] == "170.4%"   # the published figure is still what is printed


def test_the_summary_is_the_sections_lead_paragraphs(root):
    review = build(root)
    by = blocks(review)
    assert review.section["summary"] == by["tbills"]["body_md"] + "\n\n" + by["tbonds"]["body_md"]
    assert 1000 < len(review.section["summary"]) <= 3000


def test_run_events_report_each_fetch_and_part_and_add_up_to_the_review(root):
    log = EventLog()
    review = fiw.build_fixed_income_review(WEEK.ending, inputs=inputs.WeeklyInputs(WEEK, root), fetchers=fetchers(),
                                           draft=wh.no_draft, on_event=log)
    kinds = Counter(e.kind for e in log.events)
    sources = [e.label for e in log.events if e.kind == "source_finished"]
    assert sources == ["Central Bank of Kenya, Daily KES Exchange Rates", "CBK T-bond results", "Previous issue on cytonnreport.com",
                       "CBK T-bond auction results, earlier months", "CBK T-bond prospectuses", "EPRA maximum retail pump prices",
                       "Yahoo Finance, Brent crude oil futures (BZ=F)",
                       "CBK MPC press releases"]
    # CBK's result files are not fetched here (the workbook's log is the fallback); the bidding range and the inflation projection are skipped
    assert [e.label for e in log.events if e.kind == "source_failed"] == [
        "CBK T-bill auction results, earlier weeks", "KNBS CPI release, September 2026", "CBK Treasury bill and bond auction results"]
    assert kinds["part_skipped"] == 2
    counted = Counter()
    for e in log.events:
        if e.kind == "check_finished":
            counted.update(e.counts or {})
    by_status = Counter(i.status for i in review.review_items)
    # the checks' counts, plus one flagged item per unavailable part and per carried paragraph
    assert counted["clean"] == by_status["clean"] and counted["not_auto_verified"] == by_status["not_auto_verified"]
    assert counted["flagged"] + 2 + 2 == by_status["flagged"]


# ---------------------------------------------------------------------------
# Missing inputs
# ---------------------------------------------------------------------------

def test_with_no_inputs_and_no_sources_every_part_is_a_named_unavailable_block(tmp_path):
    def down(*args):
        raise ConnectionError("no route to host")

    review = build(tmp_path, fetchers=fiw.Fetchers(usd_rates=down, bulletin=down, tbonds=down, previous_issue=down, releases=down,
                                                   cpi=down, prospectuses=lambda start, end: NO_PROSPECTUSES,
                                                   brent=lambda friday: None, fuel=wh.no_fuel, mpc=lambda start, end: NO_MPC))
    by = blocks(review)
    assert {b["kind"] for b in by.values()} == {"unavailable"}
    assert list(by) == ["tbills", "tbonds", "bidding_range", "money_market", "liquidity", "eurobonds", "shilling",
                        "shilling_support", "shilling_pressure", "inflation_projection", "outlook", "borrowing"]
    assert by["tbills"]["reason"] == "The CBK Weekly Bulletin for this week is not among this week's inputs and could not be fetched."
    assert by["money_market"]["reason"] == (
        "The money market fund table and the 3-month bank placements rate have not been typed under \"Weekly analyst inputs\", "
        "and the fixed income workbook for this week is not among this week's inputs."
        " The fund table comes from the Daily Nation's Unit Trusts page, which the tool cannot fetch; "
        "without it there is no Money Market Performance paragraph, fund table or chart this week.")
    assert by["borrowing"]["reason"].startswith("The net domestic borrowing target for the fiscal year and the fiscal year's "
                                                "auction log have not been typed")
    assert by["borrowing"]["unblock"] == ("Type them under \"Weekly analyst inputs\" on the start screen, or upload the fixed "
                                          "income workbook updated for this week, and draft again.")
    assert by["tbonds"]["reason"] == "CBK T-bond results: ConnectionError: no route to host"
    assert "there is no text to carry forward" in by["outlook"]["reason"]
    assert len(review.review_items) == len(by) and {i.status for i in review.review_items} == {"flagged"}
    assert sum("ConnectionError" in w for w in review.section["warnings"]) == 6 and review.section["summary"] == ""


def test_the_bulletin_is_fetched_and_kept_when_it_was_not_uploaded(tmp_path):
    review = build(tmp_path, fetchers=fetchers(bulletin=lambda day: (BULLETIN, "https://www.centralbank.go.ke/x/Weekly CBK Bulletin.pdf")))
    assert blocks(review)["tbills"]["kind"] == "computed"
    kept = inputs.read_manifest(WEEK, tmp_path)["cbk_bulletin.pdf"]
    assert kept["fetched_from"].startswith("https://www.centralbank.go.ke/") and kept["matches"] is True
    by = blocks(review)
    # with the bulletin alone: the public parts are worked out, the workbook's parts are named as missing
    assert by["liquidity"]["kind"] == "computed" and "KESONIA" in by["liquidity"]["body_md"]
    assert by["money_market"]["kind"] == "unavailable" and by["borrowing"]["kind"] == "unavailable"
    assert [r["label"] for r in by["eurobonds_table"]["rows"]][-1] == "Weekly Change"
    # the bonds' amounts and maturities are fixed, so the table keeps its top rows with nothing typed (to 1 October 2026)
    top = {r[0]: r[1:] for r in by["eurobonds_table"]["export_grid"]}
    assert top["Amount Issued (USD)"] == ["1.0 bn", "1.0 bn", "1.2 bn", "1.0 bn", "1.5 bn"]
    assert top["Years to Maturity"] == ["1.4", "21.4", "5.6", "7.3", "4.4"]
    assert by["eurobonds_issues"]["source"]["name"] == "The bonds' published terms"
    assert {i.status for i in items(review, "Kenya Eurobonds: amount issued")} == {"not_auto_verified"}
    assert not any("Amount Issued" in w or "issue list" in w for w in review.section["warnings"])
    assert {i.status for i in items(review, "Cytonn Report: Kenya Eurobonds Performance:")} == {"clean"}   # all from the bulletin
    assert any("MTD Change row is left out" in w for w in review.section["warnings"])


def test_a_fetched_file_refused_as_the_bulletin_is_named_by_issue_and_sha256(tmp_path):
    curve = (wh.FIXTURES / "nse_yield_curve_07-10-2026.pdf").read_bytes()    # a PDF, but not the bulletin
    review = build(tmp_path, fetchers=fetchers(bulletin=lambda day: (curve, "https://www.centralbank.go.ke/x/wrong.pdf")))
    sha = hashlib.sha256(curve).hexdigest()
    refusal = [w for w in review.section["warnings"] if "not a CBK Weekly Bulletin" in w]
    assert len(refusal) == 1 and f"sha256 {sha})" in refusal[0]
    assert blocks(review)["tbills"]["kind"] == "unavailable" and "cbk_bulletin.pdf" not in inputs.read_manifest(WEEK, tmp_path)
    # a file no reader can open carries no sha256 of its own in the error, so it is added, with the issue asked for
    assert cbk_bulletin.refused(ValueError("no pages"), b"%PDF-x", WEEK.ending) == (
        f"no pages (the issue asked for: 2026-10-02; sha256 {hashlib.sha256(b'%PDF-x').hexdigest()})")
    assert cbk_bulletin.refused(ValueError(refusal[0]), b"", WEEK.ending) == refusal[0]


def test_a_bulletin_table_left_out_makes_only_its_own_parts_unavailable_and_says_so(tmp_path, monkeypatch):
    wh.break_table_6(monkeypatch, "10336.9")   # Table 6's 1 October row is one figure short
    inputs.store(WEEK, "cbk_bulletin", BULLETIN, "b.pdf", tmp_path)
    review = build(tmp_path)
    by = blocks(review)
    why = (f"CBK Weekly Bulletin of 2026-10-02 (sha256 {hashlib.sha256(BULLETIN).hexdigest()}): Table 6 could not be read "
           "and is left out: Table 6 row for 2026-10-01 has 15 figures, expected 16")
    # the part that needs Table 6 is unavailable and gives the table's own refusal as the reason
    assert by["eurobonds"]["kind"] == "unavailable" and by["eurobonds"]["reason"] == why
    assert "eurobonds_table" not in by
    # the parts read from the other tables are worked out as before
    assert by["tbills"]["kind"] == "computed" and by["liquidity"]["kind"] == "computed"
    assert by["shilling_support"]["kind"] == "computed"
    # and the section's warnings say it once, so no part passes over it in silence
    assert review.section["warnings"].count(why) == 1
    assert [i.status for i in items(review, "Kenya Eurobonds")] == ["flagged"]


# The dozen paragraphs around the shilling in the Kenya Macro Economic Review of issue 892 (the Q3'2026 Markets
# Review), as cytonnreport.com serves them: the opening line, its three bullets, "Key to note, ..." and the next heading.
MACRO_EXCERPT = (wh.FIXTURES / "cytonn_issue_892_kenya_macro_shilling_excerpt.html").read_text(encoding="utf-8")
FI_OF_A_REVIEW = "<p><strong>Liquidity:</strong></p><p>In Q3, liquidity eased.</p><p>Rates in the fixed income market have declined MTD.</p>"
REVIEW_892 = previous_issue.Issue(892, date(2026, 10, 4), {
    "global-markets-review": {"name": "Global Markets Review", "body": "", "summary": ""},   # what makes an issue a review (Issue.kind)
    "kenya-macro-economic-review": {"name": "Kenya Macro Economic Review", "body": MACRO_EXCERPT, "summary": ""},
    "fixed-income": {"name": "Fixed Income", "body": FI_OF_A_REVIEW, "summary": ""},
    "equities": {"name": "Equities", "body": PREVIOUS_EQ, "summary": ""},
})
def review_sentence(issue_id):
    """What the flag says when a Markets Review supplied the text and no twin was skipped (a quarterly, half-year or annual review)."""
    return (f"; the text is from issue {issue_id}, a Markets Review (a quarterly, half-year or annual review), not a weekly; "
            "check that it speaks of this week's period and not only of the review's")


OPENING = "The shilling is however expected to remain under pressure in 2026 as a result of:"
PRESSURE_TITLE = "Kenya Shilling: what pressures the shilling"


def pressure(issue):
    return fiw._carried(issue, "shilling_pressure", PRESSURE_TITLE, fiw.shilling_pressure_text, also=(fiw.MACRO_SECTION,))


def test_the_pressure_paragraph_is_taken_from_the_macro_section_when_the_previous_issue_is_a_markets_review(root):
    review = build(root, fetchers=fetchers(previous_issue=lambda day, ref: REVIEW_892))
    block = blocks(review)["shilling_pressure"]
    lines = block["body_md"].splitlines()
    # the opening line (it ends in a colon and is kept) and its three bullets; "Key to note, ..." and "Monetary Policy:" are not bullets
    assert block["kind"] == "carried" and lines[0] == OPENING and lines[1] == "" and len(lines) == 5
    for line, opens in zip(lines[2:], ("- An ever-present current account deficit which widened to 3.0% of GDP",
                                       "- The need for government debt servicing, continues to put pressure on forex reserves",
                                       "- Rising geopolitical tensions in the Middle East")):
        assert line.startswith(opens), line
    assert not any("Key to note" in line or "Monetary Policy" in line for line in lines)
    note = ("taken from the Kenya Macro Economic Review of issue 892, a Markets Review, not from its Fixed Income section; "
            "check the dates and the period it speaks of")
    assert block["carried_from"] == {"issue_id": 892, "url": REVIEW_892.url, "published": "2026-10-04", "kind": "review",
                                     "section": "kenya-macro-economic-review", "note": note}
    item = items(review, "Kenya Shilling: what pressures the shilling (carried forward)")[0]
    assert item.status == "flagged" and item.detail[0].message == (
        "carried forward, edit before approving: this text is copied from issue 892 on cytonnreport.com, published 2026-10-04 "
        f"and was not written for this week; {note}")
    assert item.detail[0].message.count("Markets Review") == 1 and "not a weekly" not in item.detail[0].message
    # the closing outlook still comes from Fixed Income alone, flagged in the same words as ever
    outlook = blocks(review)["outlook"]
    assert outlook["body_md"] == "Rates in the fixed income market have declined MTD." and set(outlook["carried_from"]) == {"issue_id", "url", "published", "kind"}
    assert outlook["carried_from"]["kind"] == "review"
    assert items(review, "Rates and outlook (closing paragraph) (carried forward)")[0].detail[0].message.endswith(review_sentence(892))


def test_the_fixed_income_section_wins_when_both_hold_the_paragraph():
    both = previous_issue.Issue(891, date(2026, 9, 27), {**ISSUE.sections, "kenya-macro-economic-review": REVIEW_892.sections["kenya-macro-economic-review"]})
    block = pressure(both)
    assert block["body_md"].splitlines() == [
        "The shilling is however expected to remain under pressure in 2026 as a result of:", "",
        "- An ever-present current account deficit, and,", "- The need for government debt servicing."]
    assert block["carried_from"] == {"issue_id": 891, "url": both.url, "published": "2026-09-27"}   # as a weekly issue always gave
    assert pressure(ISSUE) == block                                                                 # with no macro section: the same


def test_a_previous_issue_without_the_paragraph_says_which_sections_were_searched():
    bare = {"name": "Kenya Macro Economic Review", "body": "<p><strong>Monetary Policy:</strong></p><p>The MPC met once.</p>", "summary": ""}
    neither = previous_issue.Issue(892, date(2026, 10, 4), {"fixed-income": REVIEW_892.sections["fixed-income"], "kenya-macro-economic-review": bare})
    block = pressure(neither)
    assert block["kind"] == "unavailable" and block["reason"] == (
        "The previous issue (cytonnreport.com issue 892) has no paragraph that reads as this part: searched fixed-income and "
        "kenya-macro-economic-review of issue 892.")
    weekly = previous_issue.Issue(891, date(2026, 9, 27), {"fixed-income": REVIEW_892.sections["fixed-income"]})
    assert pressure(weekly)["reason"] == (
        "The previous issue (cytonnreport.com issue 891) has no paragraph that reads as this part: searched fixed-income of "
        "issue 891; the issue has no kenya-macro-economic-review section.")
    assert pressure(None)["reason"].startswith("The previous issue could not be read from cytonnreport.com")


def test_the_bullets_stop_at_each_thing_that_is_not_one_of_them():
    bullets = ["A current account deficit, and,", "The need for debt servicing.", "Rising tensions in the Middle East."]
    carried = OPENING + "\n\n" + "\n".join(f"- {b}" for b in bullets)
    for stop in ("Kenya's forex reserves decreased by 0.3% during the week.",                              # the old rule: in its first 40 characters
                 "Weekly Highlights",                                                                      # the old rule
                 "During the third quarter of 2026, the country's forex reserves increased by 7.1% to USD 15.0 bn.",   # anywhere in it
                 "Over the same period the months of import cover fell as forex reserves decreased.",
                 "Key to note, during the third quarter the months of import cover rose.",
                 "Monetary Policy:"):                                                                      # a heading
        assert fiw.shilling_pressure_text(["Before.", OPENING, *bullets, stop, "After."]) == carried, stop
    # a long line ending in a colon is a bullet, not a heading; and the opening line's own colon never ends anything
    long_bullet = "Rising tensions in the Middle East, which could weigh on the shilling through two channels that matter here:"
    assert fiw.shilling_pressure_text([OPENING, *bullets[:2], long_bullet, "Monetary Policy:"]) == OPENING + "\n\n" + "\n".join(
        f"- {b}" for b in (*bullets[:2], long_bullet))
    assert fiw.shilling_pressure_text([OPENING]) == OPENING and fiw.shilling_pressure_text([OPENING, "Monetary Policy:"]) == OPENING
    # five lines after the opening at most, whatever follows
    many = [f"Bullet {n}." for n in range(1, 9)]
    assert fiw.shilling_pressure_text([OPENING, *many]).splitlines()[2:] == [f"- Bullet {n}." for n in range(1, 6)]


def test_the_two_outlooks_look_only_in_their_own_section_as_before():
    macro_with_outlooks = {"name": "Kenya Macro Economic Review", "summary": "",
                           "body": "<p>Rates in the fixed income market have declined.</p><p>We maintain a cautious outlook.</p>"}
    issue = previous_issue.Issue(892, date(2026, 10, 4), {
        "kenya-macro-economic-review": macro_with_outlooks,
        "fixed-income": {"name": "Fixed Income", "body": "<p>Liquidity eased.</p>", "summary": ""},
        "equities": {"name": "Equities", "body": "<p>Turnover rose.</p>", "summary": ""}})
    old = "The previous issue (cytonnreport.com issue 892) has no paragraph that reads as this part."
    fi = fiw._carried(issue, "outlook", "Rates and outlook (closing paragraph)", fiw.outlook_text)
    eq = fiw._carried(issue, "outlook", "Equities outlook (closing paragraph)", eqw.equities_outlook_text, ("equities",))
    assert (fi["kind"], fi["reason"]) == ("unavailable", old) and (eq["kind"], eq["reason"]) == ("unavailable", old)


def test_a_workbook_for_last_week_leaves_its_parts_unavailable_with_the_reason(tmp_path):
    inputs.store(WEEK, "cbk_bulletin", BULLETIN, "b.pdf", tmp_path)
    inputs.store(WEEK, "fi_workbook", wh.fi_workbook_bytes(updated=False), "FI.xlsx", tmp_path)
    review = build(tmp_path)
    by = blocks(review)
    # a workbook for an earlier week is not read by the draft at all: each part names its week, never a sheet's refusal
    ignored = "and the uploaded fixed income workbook is for the week ending 25 Sep 2026, an earlier week, so the draft does not read it."
    assert by["money_market"]["kind"] == "unavailable" and ignored in by["money_market"]["reason"]
    assert by["borrowing"]["kind"] == "unavailable" and ignored in by["borrowing"]["reason"]
    assert by["tbills"]["kind"] == "computed"   # the bulletin still gives the auction
    assert len([w for w in review.section["warnings"] if w.startswith(
        "The uploaded fixed income workbook is for the week ending 25 Sep 2026, and this report is for the week ending 2 Oct 2026. "
        "It is for an earlier week, so the draft ignores it")]) == 1


def test_the_top_five_average_is_compared_with_last_week_when_last_weeks_workbook_is_stored(root):
    last = [(n, r - 0.0010) for n, r in wh.FUNDS]
    inputs.store(WEEK.previous, "fi_workbook", wh.fi_workbook_bytes(Week(WEEK.previous_friday), funds=last), "FI last.xlsx", root)
    b = blocks(build(root))["money_market"]
    f = figures(b)
    assert (f["top5"], f["top5_last"], f["top5_bps"]) == ("10.72%", "10.62%", "10.0 bps")
    assert "increased by 10.0 bps to 10.72% from 10.62% recorded the previous week" in b["body_md"]


# ---------------------------------------------------------------------------
# The real workbook (confidential; skipped when absent)
# ---------------------------------------------------------------------------

def test_the_real_workbook_reproduces_the_published_week(tmp_path):
    inputs.store(WEEK, "fi_workbook", wh.sample("FI_MASTERSHEET_05.10.2026.v1.xlsx"), "FI.xlsx", tmp_path)
    inputs.store(WEEK, "cbk_bulletin", BULLETIN, "b.pdf", tmp_path)
    review = build(tmp_path)
    by = blocks(review)
    money = figures(by["money_market"])
    assert money["placements"] == "9.0%" and money["cmmf"] == "11.0%"
    assert "The yield on the Cytonn Money Market Fund remained unchanged at 11.0%" in by["money_market"]["body_md"]
    # The equities team's rule (this week's five highest rates) gives 10.77%; the issue printed 10.75%, from a stale list
    # of five named funds.  The difference is expected and is not tuned away.
    assert money["top5"] == "10.77%"
    assert len(by["mmf_table"]["rows"]) == 34 and by["mmf_table"]["title"].endswith("as published on 2nd October 2026")
    assert by["mmf_table"]["source"]["name"] == "Business Daily"
    liquidity = figures(by["liquidity"])
    assert (liquidity["rate_bps"], liquidity["volume_change"]) == ("0.04 bps", "34.4%")
    # #38.2026 printed "eased, with ... decreasing by 0.04 bps to 8.8%"; since 10 and 22 Dec the tool words it as #46 and
    # #50.2026 do, a move too small to show the rate change "to remain relatively unchanged".  The figures are unchanged.
    assert ("liquidity in the money markets eased with the average interbank rate decreasing by 0.04 bps to remain relatively "
            "unchanged at 8.8%") in by["liquidity"]["body_md"]
    assert by["borrowing"]["body_md"] == ("The government is 245.3% ahead of its prorated net domestic borrowing target of Kshs 242.5 bn, "
                                          "having a net borrowing position of Kshs 594.8 bn (inclusive of T-bills).")
    table = {r["label"]: r for r in by["eurobonds_table"]["rows"]}
    assert [table["02-Jan-26"][k] for k in ("2018_10y", "2018_30y", "2019_12y", "2021_13y", "2024_7y")] == ["6.1%", "8.8%", "7.2%", "7.8%", "7.1%"]
    assert table["YTD Change"]["2018_10y"] == "1.6%"
    issues = {r["issue"]: r for r in by["eurobonds_issues"]["rows"]}
    # Worked out, so they differ from the printed (stale) fixed rows by design: 2028-02-28 less 2026-10-01 is 1.4 years.
    assert (issues["2018 10-year issue"]["years"], issues["2018 10-year issue"]["amount_bn"]) == ("1.4", "1.0")
    assert issues["2019 12-year issue"]["amount_bn"] == "1.2"
    # every typed figure agrees with the published one where both exist: no "sources disagree" anywhere
    assert not [f for i in review.review_items if isinstance(i.detail, list) for f in i.detail if f.kind == SOURCES_DISAGREE]
    assert figures(by["shilling_support"])["north_america_share"] == "50.3%"


# ---------------------------------------------------------------------------
# A twin skipped by the previous-issue lookup is said on the carried text it affects
# ---------------------------------------------------------------------------

def previous_by_lookup(friday):
    """The real previous_issue lookup over the fixture's metadata, as it would run for the week ending ``friday``."""
    site = fx.site(fx.ISSUES, fx.newest_as_of(fx.ISSUES, friday))
    return lambda day, ref: previous_issue.find_previous_issue(friday, site)


TWIN_SENTENCE = ("the lookup skipped issue 850 on cytonnreport.com, a copy of this issue with its charts stripped; "
                 "the text is from issue 849, a weekly")


def test_the_week_ending_27_february_finds_the_outlook_in_849_and_says_it_skipped_850(root):
    review = build(root, fetchers=fetchers(previous_issue=previous_by_lookup(date(2026, 2, 27))))
    outlook = blocks(review)["outlook"]
    assert outlook["kind"] == "carried" and "(issue 849)" in outlook["body_md"]  # 850's Fixed Income has no such paragraph
    assert outlook["carried_from"] == {"issue_id": 849, "url": "https://cytonnreport.com/api/series/1/research-reports/849",
                                       "published": "2026-02-22", "kind": "weekly", "skipped": [850]}
    flagged = items(review, "Rates and outlook (closing paragraph) (carried forward)")[0]
    assert flagged.status == "flagged" and flagged.detail[0].message == (
        "carried forward, edit before approving: this text is copied from issue 849 on cytonnreport.com, published 2026-02-22 "
        f"and was not written for this week; {TWIN_SENTENCE}")
    # the shilling paragraph and the Equities outlook come from the same issue and say the same
    assert blocks(review)["shilling_pressure"]["carried_from"]["skipped"] == [850]


def test_a_review_used_after_a_twin_is_skipped_is_named_as_one_and_the_shilling_lookup_is_still_not_found(root):
    review = build(root, fetchers=fetchers(previous_issue=previous_by_lookup(date(2026, 1, 9))))
    outlook = blocks(review)["outlook"]
    assert outlook["carried_from"]["issue_id"] == 840 and outlook["carried_from"]["kind"] == "review"
    assert outlook["carried_from"]["skipped"] == [841]
    message = items(review, "Rates and outlook (closing paragraph) (carried forward)")[0].detail[0].message
    assert message.endswith("the lookup skipped issue 841 on cytonnreport.com, a copy of this issue with its charts stripped; "
                            "the text is from issue 840, a Markets Review")
    # 840 is also a review and has no such paragraph in Fixed Income or Kenya Macro: not found, as for 841 (not chased here)
    assert blocks(review)["shilling_pressure"]["kind"] == "unavailable"


def test_nothing_is_added_to_the_carried_text_when_no_twin_was_skipped(root):
    review = build(root, fetchers=fetchers(previous_issue=previous_by_lookup(date(2026, 4, 17))))  # 861: its twin has the lower id
    outlook = blocks(review)["outlook"]
    assert set(outlook["carried_from"]) == {"issue_id", "url", "published"}
    assert items(review, "Rates and outlook (closing paragraph) (carried forward)")[0].detail[0].message.endswith(
        "published 2026-04-12 and was not written for this week")


def test_the_flag_names_the_issue_used_its_kind_and_every_issue_skipped():
    block = computed.carried_block("outlook", "Outlook", "Old text.", {
        "issue_id": 888, "url": "u", "published": "2026-09-20", "kind": "weekly", "skipped": [889]})
    assert computed.carried_flag(block).message == (
        "carried forward, edit before approving: this text is copied from issue 888 on cytonnreport.com, published 2026-09-20 "
        "and was not written for this week; the lookup skipped issue 889 on cytonnreport.com, a copy of this issue with its "
        "charts stripped; the text is from issue 888, a weekly")
    several = computed.carried_block("outlook", "Outlook", "Old text.", {
        "issue_id": 840, "url": "u", "published": "2026-01-04", "kind": "review", "skipped": [841, 842],
        "section": "kenya-macro-economic-review", "note": "taken from another section"})
    assert computed.carried_flag(several).message.endswith(
        "was not written for this week; the lookup skipped issues 841 and 842 on cytonnreport.com, copies of this issue with "
        "their charts stripped; the text is from issue 840, a Markets Review; taken from another section")


# ---------------------------------------------------------------------------
# A Markets Review that supplies the carried text is named in the flag, whether or not a twin was skipped
# ---------------------------------------------------------------------------

def previous_issue_for(friday):
    return previous_by_lookup(friday)(friday, None)


def outlook_flag(review):
    return items(review, "Rates and outlook (closing paragraph) (carried forward)")[0].detail[0].message


def copied_from(issue_id, published):
    return (f"carried forward, edit before approving: this text is copied from issue {issue_id} on cytonnreport.com, "
            f"published {published} and was not written for this week")


@pytest.mark.parametrize("friday, used, published", [
    (date(2026, 1, 23), 843, "2026-01-18"),   # the markets outlook issue, which has the same Global Markets sections
    (date(2026, 4, 10), 859, "2026-04-05"),   # Q1
    (date(2026, 7, 10), 877, "2026-07-05"),   # H1
    (date(2026, 10, 9), 892, "2026-10-04"),   # Q3
])
def test_a_review_that_supplies_the_fixed_income_outlook_is_named_in_the_flag(root, friday, used, published):
    review = build(root, fetchers=fetchers(previous_issue=previous_by_lookup(friday)))
    carried = blocks(review)["outlook"]["carried_from"]
    assert carried == {"issue_id": used, "url": f"https://cytonnreport.com/api/series/1/research-reports/{used}",
                       "published": published, "kind": "review"}   # no twin was skipped, so no "skipped"
    assert outlook_flag(review) == copied_from(used, published) + review_sentence(used)


@pytest.mark.parametrize("friday, used, published", [
    (date(2026, 4, 10), 859, "2026-04-05"),
    (date(2026, 7, 10), 877, "2026-07-05"),
    (date(2026, 10, 9), 892, "2026-10-04"),
])
def test_a_review_that_supplies_the_equities_outlook_is_named_in_the_flag(friday, used, published):
    block = fiw._carried(previous_issue_for(friday), "outlook", "Equities outlook (closing paragraph)", eqw.equities_outlook_text, ("equities",))
    assert block["kind"] == "carried" and block["carried_from"]["kind"] == "review"
    assert computed.carried_flag(block).message == copied_from(used, published) + review_sentence(used)


def test_the_week_ending_23_january_finds_no_equities_outlook_in_the_markets_outlook_issue():
    block = fiw._carried(previous_issue_for(date(2026, 1, 23)), "outlook", "Equities outlook (closing paragraph)", eqw.equities_outlook_text, ("equities",))
    assert block["kind"] == "unavailable"   # nothing is carried, so there is no flag to add a sentence to


def test_a_review_that_supplies_the_shilling_text_from_its_own_fixed_income_is_named_once(root):
    review = build(root, fetchers=fetchers(previous_issue=previous_by_lookup(date(2026, 4, 10))))   # 859: the text is in Fixed Income
    block = blocks(review)["shilling_pressure"]
    assert block["kind"] == "carried" and "section" not in block["carried_from"] and block["carried_from"]["kind"] == "review"
    message = items(review, "Kenya Shilling: what pressures the shilling (carried forward)")[0].detail[0].message
    assert message == copied_from(859, "2026-04-05") + review_sentence(859)


def test_the_shilling_text_taken_from_the_kenya_macro_section_does_not_say_the_kind_twice(root):
    review = build(root, fetchers=fetchers(previous_issue=lambda day, ref: REVIEW_892))
    message = items(review, "Kenya Shilling: what pressures the shilling (carried forward)")[0].detail[0].message
    assert message.count("Markets Review") == 1 and "not a weekly" not in message
    assert blocks(review)["shilling_pressure"]["carried_from"]["kind"] == "review"   # the data says it, the message already did


def test_a_plain_weekly_week_is_unchanged(root):
    review = build(root, fetchers=fetchers(previous_issue=previous_by_lookup(date(2026, 4, 3))))   # 856, the weekly of 29 March
    carried = blocks(review)["outlook"]["carried_from"]
    assert carried == {"issue_id": 856, "url": "https://cytonnreport.com/api/series/1/research-reports/856", "published": "2026-03-29"}
    assert outlook_flag(review) == copied_from(856, "2026-03-29")


def test_a_weekly_used_after_a_twin_was_skipped_keeps_the_message_of_the_twin_change(root):
    review = build(root, fetchers=fetchers(previous_issue=previous_by_lookup(date(2026, 2, 27))))
    assert outlook_flag(review) == copied_from(849, "2026-02-22") + "; " + TWIN_SENTENCE
    assert "Markets Review" not in outlook_flag(review) and "not a weekly" not in outlook_flag(review)


def test_a_review_used_after_a_twin_was_skipped_says_its_kind_once(root):
    review = build(root, fetchers=fetchers(previous_issue=previous_by_lookup(date(2026, 1, 9))))   # 841 skipped, 840 used
    message = outlook_flag(review)
    assert message.count("Markets Review") == 1 and "not a weekly" not in message
    assert message.endswith("the text is from issue 840, a Markets Review")


def test_the_flag_adds_the_review_sentence_only_where_the_kind_is_not_already_said():
    base = {"issue_id": 892, "url": "u", "published": "2026-10-04"}
    review = computed.carried_flag(computed.carried_block("o", "Outlook", "Text.", {**base, "kind": "review"})).message
    assert review == copied_from(892, "2026-10-04") + review_sentence(892)
    weekly = computed.carried_flag(computed.carried_block("o", "Outlook", "Text.", base)).message
    assert weekly == copied_from(892, "2026-10-04")   # no kind: nothing is added
    macro = computed.carried_flag(computed.carried_block("o", "Outlook", "Text.", {
        **base, "kind": "review", "section": "kenya-macro-economic-review", "note": "taken from the Kenya Macro Economic Review of issue 892, a Markets Review"})).message
    assert macro == copied_from(892, "2026-10-04") + "; taken from the Kenya Macro Economic Review of issue 892, a Markets Review"
    twin = computed.carried_flag(computed.carried_block("o", "Outlook", "Text.", {**base, "kind": "review", "skipped": [893]})).message
    assert twin.count("Markets Review") == 1 and "not a weekly" not in twin


# ---------------------------------------------------------------------------
# A Cytonn Monthly that supplies the carried text is named in the flag; the issue chosen is the same as before
# ---------------------------------------------------------------------------

def monthly_sentence(issue_id, published):
    return (f"; the text is from issue {issue_id}, the Cytonn Monthly of {published}, not a weekly; check that it speaks of this "
            "week and not only of the month")


@pytest.mark.parametrize("friday, used, published", [
    (date(2026, 2, 6), 845, "2026-02-01"),    # the January Monthly
    (date(2026, 9, 11), 886, "2026-09-06"),   # the August Monthly
])
def test_a_monthly_that_supplies_the_fixed_income_outlook_is_named_in_the_flag(root, friday, used, published):
    review = build(root, fetchers=fetchers(previous_issue=previous_by_lookup(friday)))
    carried = blocks(review)["outlook"]["carried_from"]
    assert carried == {"issue_id": used, "url": f"https://cytonnreport.com/api/series/1/research-reports/{used}",
                       "published": published, "kind": "monthly"}
    assert outlook_flag(review) == copied_from(used, published) + monthly_sentence(used, published)
    assert "Markets Review" not in outlook_flag(review)


def test_a_monthly_that_supplies_the_equities_outlook_is_named_in_the_flag():
    block = fiw._carried(previous_issue_for(date(2026, 2, 6)), "outlook", "Equities outlook (closing paragraph)",
                         eqw.equities_outlook_text, ("equities",))
    assert block["carried_from"]["kind"] == "monthly"
    assert computed.carried_flag(block).message == copied_from(845, "2026-02-01") + monthly_sentence(845, "2026-02-01")


def test_the_flag_words_a_monthly_and_a_monthly_after_a_skipped_twin():
    base = {"issue_id": 897, "url": "u", "published": "2026-11-01", "kind": "monthly"}
    alone = computed.carried_flag(computed.carried_block("o", "Outlook", "Text.", base)).message
    assert alone == copied_from(897, "2026-11-01") + monthly_sentence(897, "2026-11-01")
    undated = computed.carried_flag(computed.carried_block("o", "Outlook", "Text.", {**base, "published": None})).message
    assert undated.endswith("; the text is from issue 897, the Cytonn Monthly, not a weekly; check that it speaks of this "
                            "week and not only of the month")
    twin = computed.carried_flag(computed.carried_block("o", "Outlook", "Text.", {**base, "skipped": [898]})).message
    assert twin.endswith("the lookup skipped issue 898 on cytonnreport.com, a copy of this issue with its charts stripped; "
                         "the text is from issue 897, a Cytonn Monthly")
    assert twin.count("Cytonn Monthly") == 1 and "not a weekly" not in twin


def test_a_change_that_rounds_to_zero_is_shown_to_three_decimals_and_still_checks_exactly():
    def change(new, old):
        return a_figure("c", "Change", PLAIN_PCT, 1, {"a": an_input(new, SOURCE, "CBK"), "b": an_input(old, SOURCE, "CBK")},
                        computed.pct_change("a", "b"))
    for new, shown in ((10004, "0.040%"), (9996, "0.040%")):
        fig = change(new, 10000)
        assert fig["decimals"] == 3 and fig["display"].lstrip("(-").startswith("0.04")
        assert computed.check_figure_record(_block(fig), fig) == ([], "")
        tampered = {**fig, "display": "0.0%"}
        assert [f.kind for f in computed.check_figure_record(_block(tampered), tampered)[0]] == [MISMATCH]
    exact = change(10000, 10000)
    assert exact["decimals"] == 1 and exact["display"] == "0.0%"      # a true zero keeps the usual precision
    assert change(10050, 10000)["decimals"] == 1                      # a move that shows at one decimal is untouched


def test_a_mixed_eurobond_week_names_the_biggest_riser_and_the_biggest_faller(root, monkeypatch):
    from cytonn_weekly.weekly import fi_workbook
    real, flipped = fiw._yield_on, fi_workbook.EUROBOND_ISSUES[0][5]

    def mixed(series, bulletin, day, maturity, **_kw):
        value, where, other, other_where = real(series, bulletin, day, maturity)
        return (20 - value, where, None, None) if maturity == flipped and value is not None else (value, where, other, other_where)
    monkeypatch.setattr(fiw, "_yield_on", mixed)
    block = blocks(build(root))["eurobonds"]
    by_key = {f["key"]: f for f in block["figures"]}
    body = block["body_md"]   # as issue #45.2026 prints it: names without "Eurobond", "increased the most by", "decreased the most by"
    assert "registered a mixed performance with the " in body and " issued in " in body and "Eurobond issued" not in body
    assert " increased the most by " in body and " while the yields on the " in body and " decreased the most by " in body
    assert {"riser_bps", "riser_yield", "riser_previous", "faller_bps", "faller_yield", "faller_previous"} <= by_key.keys()
    assert not [k for k in by_key if k.startswith("biggest")]
    # What the record says and what the sentence prints must agree: no mismatch, no missing figure, no unworkable input.
    # A "sources disagree" is allowed: the synthetic workbook's yields differ from the bulletin's for the riser's issue.
    problems = {key: [(flag.kind, flag.message) for flag in computed.check_figure_record(block, fig)[0] if flag.kind != SOURCES_DISAGREE]
                for key, fig in by_key.items()}
    assert not any(problems.values()), {key: found for key, found in problems.items() if found}


def test_a_week_with_every_eurobond_moving_one_way_keeps_the_single_bond_sentence(root):
    block = blocks(build(root))["eurobonds"]
    assert "led by" not in block["body_md"] and "increasing the most by" in block["body_md"]
    assert {f["key"] for f in block["figures"]} == {"biggest_bps", "biggest_yield", "biggest_previous"}


def test_a_file_left_out_of_the_bond_results_is_named_and_what_is_included_does_not_change():
    base = "/uploads/historical_treasury_bond_results/"
    names = ["Tap Sale IFB1 DATED 05-10-2026.pdf", "Switch FXD4 DATED 05-10-2026.pdf", "Auction results.pdf",
             "Auction DATED 12-10-2026.pdf"]
    listing = "".join(f'<a href="{base}{n}">x</a>' for n in names).encode()

    def get(url):
        return listing if not url.endswith(".pdf") else b"%PDF"
    out = cbk_auctions.fetch_period_tbonds(date(2026, 10, 3), date(2026, 10, 9), get=get)
    why = {s["file"]: s["why"] for s in out["skipped_files"]}
    assert len(why) == 2
    assert "no value date could be read" in why["Auction results.pdf"]
    assert "its value date 2026-10-12 is outside 2026-10-03 to 2026-10-09" in why["Auction DATED 12-10-2026.pdf"]
    assert [a["value_date"] for a in out["auctions"]] == ["2026-10-05", "2026-10-05"]   # inclusion is as before


def test_tbonds_blocks_says_when_a_tap_sale_a_switch_or_a_file_is_left_out():
    results = {"auctions": [
        {"kind": "tap", "value_date": "2026-10-05", "url": "https://cbk.example/tap.pdf"},
        {"kind": "switch", "value_date": "2026-10-05", "url": "https://cbk.example/switch.pdf"}],
        "skipped_files": [{"file": "odd name.pdf", "why": "its name has no value date"}]}
    problems = []
    fiw.tbonds_blocks(results, None, WEEK, problems)
    assert any("tap sale result with value date 2026-10-05 is not printed here" in p for p in problems)
    assert any("switch result with value date 2026-10-05 is not printed here" in p for p in problems)
    assert "T-Bonds Primary Market: the CBK result file odd name.pdf was left out because its name has no value date." in problems


# ---------------------------------------------------------------------------
# Inflation: one sentence of the closing outlook, from KNBS's own release
# ---------------------------------------------------------------------------

def _cpi(month, yy):
    return {"source_url": f"https://knbs.example/{month:%Y-%m}.pdf", "month": month.isoformat(), "divisions": [], "drivers": [],
            "total": {"name": "Total", "weight": 100.0, "mm_pct": 0.1, "yy_pct": yy}}


def _cpi_fetcher(by_month):
    def get(month):
        if month.strftime("%Y-%m") not in by_month:
            raise LookupError(f"no release for {month:%B %Y}")
        return _cpi(month, by_month[month.strftime("%Y-%m")])
    return get


def test_the_inflation_sentence_names_the_direction_the_months_and_where_the_rate_sits_against_the_band():
    sept, aug = date(2026, 9, 1), date(2026, 8, 1)
    up = fiw.inflation_block(_cpi(sept, 7.3), _cpi(aug, 7.1))
    assert up["body_md"] == "Inflation rose to 7.3% in September 2026 from 7.1% in August 2026, within the CBK's target range of 2.5%-7.5%."
    assert figures(up) == {"inflation": "7.3%", "inflation_before": "7.1%", "target_low": "2.5%", "target_high": "7.5%"}
    assert fiw.inflation_block(_cpi(sept, 6.4), _cpi(aug, 6.6))["body_md"].startswith(
        "Inflation eased to 6.4% in September 2026 from 6.6% in August 2026, within")
    assert fiw.inflation_block(_cpi(sept, 6.5), _cpi(aug, 6.5))["body_md"].startswith(
        "Inflation was unchanged at 6.5% in September 2026, the same as in August 2026, within")
    assert ", above the CBK's target range of 2.5%-7.5%." in fiw.inflation_block(_cpi(sept, 7.8), _cpi(aug, 7.3))["body_md"]
    assert ", below the CBK's target range of 2.5%-7.5%." in fiw.inflation_block(_cpi(sept, 2.1), _cpi(aug, 2.4))["body_md"]


def test_the_latest_cpi_month_is_the_month_before_the_week_ends_in():
    assert fiw.cpi_months(WEEK) == (date(2026, 9, 1), date(2026, 8, 1))
    assert fiw.cpi_months(Week(date(2027, 1, 8))) == (date(2026, 12, 1), date(2026, 11, 1))   # across the year end


def test_the_carried_outlook_loses_its_inflation_clause_only_when_a_fresh_one_is_worked_out():
    para = ("Rates in the fixed income market have declined MTD. The decline comes despite the CBK's decision to pause at 8.75%, "
            "with inflation remaining elevated at 7.3% but within the CBK's target range of 2.5%-7.5%. The government is 235.8% "
            "ahead of its prorated net domestic borrowing target of Kshs 224.8 bn. We expect investors to prefer short papers.")
    assert "with inflation remaining elevated at 7.3%" in fiw.outlook_text([para])
    assert fiw.outlook_text([para], drop_inflation=True) == (
        "Rates in the fixed income market have declined MTD. The decline comes despite the CBK's decision to pause at 8.75%. "
        "We expect investors to prefer short papers.")


def test_the_closing_outlook_gets_a_fresh_inflation_sentence_that_continues_the_carried_paragraph(root):
    by = blocks(build(root, fetchers=fetchers(cpi=_cpi_fetcher({"2026-09": 6.5, "2026-08": 6.6}))))
    assert by["inflation"]["body_md"] == (
        "Inflation eased to 6.5% in September 2026 from 6.6% in August 2026, within the CBK's target range of 2.5%-7.5%.")
    assert by["inflation"]["continues"] == "outlook"
    assert "Inflation stood at 6.6%" not in by["outlook"]["body_md"]   # last week's sentence is replaced, not repeated
    order = list(by)
    assert order.index("inflation") == order.index("outlook") + 1
    if by["borrowing"]["kind"] == "computed":
        assert by["borrowing"]["continues"] == "inflation"


def test_a_cpi_release_that_cannot_be_read_leaves_the_carried_inflation_sentence_alone(root):
    review = build(root, fetchers=fetchers(cpi=_cpi_fetcher({"2026-09": 6.5})))   # August's release is missing
    by = blocks(review)
    assert "inflation" not in by
    assert "Inflation stood at 6.6%" in by["outlook"]["body_md"]


def test_the_word_export_prints_the_carried_paragraph_then_the_inflation_sentence_then_the_borrowing_sentence(root):
    import io

    from docx import Document

    from cytonn_weekly.report_sections import BY_SLUG
    from cytonn_weekly.weekly import export

    review = build(root, fetchers=fetchers(cpi=_cpi_fetcher({"2026-09": 6.5, "2026-08": 6.6})))
    review.report_type, review.period, review.run_id = "weekly", "Week ending 2026-10-02", 1
    buf = io.BytesIO()
    export.build_weekly_document([(BY_SLUG["fixed_income"], review)], "Week ending 2026-10-02", summary=False).save(buf)
    text = [p.text for p in Document(io.BytesIO(buf.getvalue())).paragraphs]
    inflation = "Inflation eased to 6.5% in September 2026 from 6.6% in August 2026, within the CBK's target range of 2.5%-7.5%."
    paragraph = next(t for t in text if t.startswith("Rates in the fixed income market have declined MTD"))
    assert inflation in paragraph                                  # in the outlook's paragraph, not a paragraph of its own
    assert paragraph.index(inflation) > paragraph.index("We expect investors")   # after the carried text
    assert "Inflation" not in text                                 # and no heading of its own
    if blocks(review)["borrowing"]["kind"] == "computed":
        assert paragraph.index("net domestic borrowing target") > paragraph.index(inflation)


# ---------------------------------------------------------------------------
# T-bond prospectus: the terms CBK prints before an offer closes
# ---------------------------------------------------------------------------

from pathlib import Path   # noqa: E402

from cytonn_weekly.fixed_income import tbond_prospectus as tbp   # noqa: E402

PROSPECTUS_PDF = (Path(__file__).parent / "fixtures" / "sources" / "cbk_tbond_prospectus_2026-12-14_fxd1-2020-015.pdf").read_bytes()
PROSPECTUS_TEXT = (
    "The re-opening of FXD1/2020/015 offered 26 Nov to 9 Dec 2026 prints: a 15-year tenor with 8.2 years to maturity, a coupon "
    "of 12.756, 10% withholding tax and Kshs 30 billion.")


def test_a_one_bond_prospectus_is_read_from_the_real_cbk_file():
    terms = tbp.parse_prospectus(tbp._pdf_text(PROSPECTUS_PDF))
    assert (terms["issue"], terms["kind"], terms["tenor_years"], terms["years_to_maturity"]) == ("FXD1/2020/015", "reopening", 15, 8.2)
    assert (terms["coupon_pct"], terms["withholding_tax_pct"], terms["amount_bn"]) == (12.756, 10.0, 30.0)
    assert (terms["sale_start"], terms["sale_end"]) == (date(2026, 11, 26), date(2026, 12, 9))
    assert (terms["auction_date"], terms["settlement_date"], terms["maturity_date"]) == (
        date(2026, 12, 9), date(2026, 12, 14), date(2035, 2, 5))


def test_a_file_that_is_not_a_one_bond_prospectus_is_refused_not_guessed():
    text = tbp._pdf_text(PROSPECTUS_PDF)
    with pytest.raises(ValueError, match="years_to_maturity, coupon_pct"):   # two bonds, one value each: never shared out
        tbp.parse_prospectus(text.replace("ISSUE NUMBER (S) FXD1/2020/015", "ISSUE NUMBER (S) FXD1/2020/015 FXD1/2023/005", 1))
    with pytest.raises(ValueError, match="switch auction"):
        tbp.parse_prospectus("PROSPECTUS FOR SWITCH AUCTION FROM TREASURY BOND ISSUE NO. FXD1/2012/015\n" + text)
    with pytest.raises(ValueError, match="does not open as a prospectus"):
        tbp.parse_prospectus("TREASURY BOND AUCTION RESULTS\nISSUE NUMBER (S) FXD1/2020/015")
    with pytest.raises(ValueError, match="a term could not be read: coupon_pct"):
        tbp.parse_prospectus(text.replace("COUPON RATES 12.7560\n", ""))


def test_a_prospectus_for_three_bonds_is_read_from_the_real_cbk_file_and_worded_as_issue_50_prints_it():
    name = "cbk_tbond_prospectus_2027-01-11_fxd1-2019-015_fxd1-2019-020_fxd1-2026-030.pdf"
    text = tbp._pdf_text((Path(__file__).parent / "fixtures" / "sources" / name).read_bytes())
    terms = tbp.parse_prospectus(text)
    assert tbp.parse_prospectus("5\n" + text) == terms   # two of CBK's files print a stray "5" above the title
    [block] = fiw.prospectus_blocks({**NO_PROSPECTUSES, "prospectuses": [{**terms, "url": "https://cbk.example/p.pdf"}]}, [])
    assert block["body_md"] == (
        "During the week, the Central Bank of Kenya announced the reopening of the 15-year, 20-year and 30-year fixed coupon "
        "Treasury bonds, FXD1/2019/015, FXD1/2019/020 and FXD1/2026/030, seeking to raise Kshs 70.0 bn for budgetary support. "
        "FXD1/2019/015 has a fixed coupon rate of 12.9% and a remaining tenor of 7.0 years to maturity, FXD1/2019/020 has a fixed "
        "coupon rate of 12.9% and a remaining tenor of 12.2 years to maturity and FXD1/2026/030 has a fixed coupon rate of 12.5% "
        "and a remaining tenor of 29.3 years to maturity. The period of sale opened on 15th December 2026 and closes on 6th "
        "January 2027, with the auction and settlement dates set for 6th January 2027 and 11th January 2027, respectively.")
    for fig in block["figures"]:
        assert computed.check_figure_record(block, fig)[0] == []


def _prospectus_getter(files):
    """CBK's treasury bonds page linking each file, and each file's bytes."""
    names = list(files)
    html = "".join(f'<a href="/uploads/treasury_bonds_prospectuses/{n}">{n}</a>' for n in names)
    urls = {url: files[n] for url, n in zip(tbp.latest_pdf_links(html, tbp.PROSPECTUS_FOLDER), names)}

    def get(url):
        return html.encode() if url == tbp.TBOND_LISTING else urls[url]
    return get


def test_the_weeks_prospectus_is_the_one_whose_period_of_sale_opens_in_the_week():
    get = _prospectus_getter({"111_DECEMBER_2026_FXD1-2020-015_DATED__14-Dec-2026.pdf": PROSPECTUS_PDF,
                              "222_NOT_A_PROSPECTUS.pdf": b"%PDF-1.4 not really"})
    this = tbp.fetch_prospectuses(date(2026, 11, 23), date(2026, 11, 27), get)
    assert [p["issue"] for p in this["prospectuses"]] == ["FXD1/2020/015"]
    assert [u["rank"] for u in this["unread"]] == [1] and this["unread"][0]["file"] == "222_NOT_A_PROSPECTUS.pdf"
    assert tbp.fetch_prospectuses(date(2026, 11, 30), date(2026, 12, 4), get)["prospectuses"] == []   # it opened the week before


def test_the_prospectus_paragraph_gives_only_the_terms_cbk_prints():
    terms = {**tbp.parse_prospectus(tbp._pdf_text(PROSPECTUS_PDF)), "url": "https://cbk.example/p.pdf"}
    fetched = {**NO_PROSPECTUSES, "prospectuses": [terms]}
    block = fiw.prospectus_blocks(fetched, [])[0]
    assert block["id"] == "tbond_prospectus" and block["body_md"] == (
        "During the week, the Central Bank of Kenya released a prospectus for the re-opening of FXD1/2020/015, a 15-year fixed "
        "coupon treasury bond with 8.2 years to maturity. The bond carries a coupon rate of 12.8% and Kshs 30.0 bn is on offer. "
        "The offer runs from 26th November 2026 to 9th December 2026, with the auction on 9th December 2026 and settlement on "
        "14th December 2026. The bond attracts a withholding tax of 10.0%.")
    assert figures(block) == {"years_to_maturity": "8.2", "coupon": "12.8%", "amount_bn": "30.0", "tenor_years": "15",
                              "withholding_tax": "10.0%"}


def test_the_draft_has_a_prospectus_part_only_when_cbk_published_one_and_says_when_a_new_file_is_unreadable(root):
    terms = {**tbp.parse_prospectus(tbp._pdf_text(PROSPECTUS_PDF)), "url": "https://cbk.example/p.pdf"}
    by = blocks(build(root, fetchers=fetchers(prospectuses=lambda start, end: {**NO_PROSPECTUSES, "prospectuses": [terms]})))
    order = list(by)
    assert "tbond_prospectus" in by and order.index("tbond_prospectus") < order.index("bidding_range")
    assert "tbond_prospectus" not in blocks(build(root))
    unread = {**NO_PROSPECTUSES, "unread": [{"file": "new.pdf", "why": "ValueError: it lists 2 bonds", "rank": 0},
                                            {"file": "old.pdf", "why": "ValueError: x", "rank": 4}]}
    warnings = build(root, fetchers=fetchers(prospectuses=lambda start, end: unread)).section["warnings"]
    assert any("new.pdf" in w and "lists 2 bonds" in w for w in warnings) and not any("old.pdf" in w for w in warnings)


def test_the_two_bond_reopening_results_of_23_november_2026_are_read_whole():
    path = Path(__file__).parent / "fixtures" / "sources" / "cbk_tbond_2026-11-23_reopening_fxd1-2019-015_sdb1-2011-030.pdf"
    tables, text = cbk_auctions._tables_and_text(path.read_bytes())
    got = cbk_auctions.parse_tbond_results(tables, text)
    assert got["total_offered_kes_bn"] == 50.0 and round(got["total_subscription_pct"], 1) == 171.1
    assert [(r["issue"], r["years_to_maturity"], r["coupon_pct"], r["avg_rate_pct"]) for r in got["rows"]] == [
        ("FXD1/2019/015", 7.2, 12.857, 12.6193), ("SDB1/2011/030", 14.2, 12.0, 13.5931)]
    assert [round(r["accepted_kes_bn"], 2) for r in got["rows"]] == [38.66, 13.53]


# ---------------------------------------------------------------------------
# Inflation drivers: Brent crude (EPRA's pump prices and the electricity charge are to follow)
# ---------------------------------------------------------------------------

from cytonn_weekly.fixed_income import brent as brent_prices   # noqa: E402


def _brent_history(rows):
    return lambda start, end: [(d, c) for d, c in rows if start <= d < end]


NOVEMBER_BRENT = [(date(2026, 10, 29), 114.0), (date(2026, 10, 30), 113.4), (date(2026, 11, 2), 111.0), (date(2026, 11, 26), 95.0),
                  (date(2026, 11, 27), 96.2)]


def test_brent_is_the_close_on_the_friday_and_the_last_close_of_the_month_before():
    got = brent_prices.fetch_brent(date(2026, 11, 27), _brent_history(NOVEMBER_BRENT))
    assert (got["close"], got["close_date"], got["base_close"], got["base_date"]) == (96.2, "2026-11-27", 113.4, "2026-10-30")
    held = brent_prices.fetch_brent(date(2026, 11, 28), _brent_history(NOVEMBER_BRENT))   # a day with no bar: the last close before it
    assert held["close_date"] == "2026-11-27"
    for rows, why in ((NOVEMBER_BRENT[:2], "no BZ=F close from"), (NOVEMBER_BRENT[2:], "no month-end to compare with")):
        with pytest.raises(LookupError, match=why):
            brent_prices.fetch_brent(date(2026, 11, 27), _brent_history(rows))


def test_the_brent_sentence_gives_the_close_the_month_to_date_move_and_both_dates():
    block = fiw.inflation_drivers_block(brent_prices.fetch_brent(date(2026, 11, 27), _brent_history(NOVEMBER_BRENT)))
    assert block["id"] == "inflation_drivers" and block["body_md"] == (
        "Brent crude closed at USD 96.2 per barrel on 27th November 2026, down 15.2% month to date from USD 113.4 per barrel "
        "on 30th October 2026.")
    assert figures(block) == {"brent": "96.2", "brent_base": "113.4", "brent_change": "15.2%"}
    rose = {**brent_prices.fetch_brent(date(2026, 11, 27), _brent_history(NOVEMBER_BRENT)), "close": 120.0}
    assert "up 5.8% month to date from USD 113.4" in fiw.inflation_drivers_block(rose)["body_md"]
    flat = {**rose, "close": 113.4}
    assert fiw.inflation_drivers_block(flat)["body_md"].endswith("unchanged month to date from USD 113.4 per barrel on 30th October 2026.")
    assert fiw.inflation_drivers_block(None) is None


def test_the_draft_has_an_inflation_drivers_part_only_when_brent_could_be_read(root):
    brent = brent_prices.fetch_brent(date(2026, 10, 2), _brent_history([(date(2026, 9, 30), 70.0), (date(2026, 10, 2), 72.0)]))
    by = blocks(build(root, fetchers=fetchers(brent=lambda friday: brent)))
    order = list(by)
    assert by["inflation_drivers"]["kind"] == "computed" and order.index("inflation_drivers") > order.index("shilling")
    assert "inflation_drivers" not in blocks(build(root))


class _Form:
    """The typed values of the Inflation drivers group, as a builder reads them (WeeklyInputs.analyst.field)."""

    def __init__(self, **values):
        self.values = values

    def field(self, key):
        from cytonn_weekly.weekly import analyst

        value = self.values.get(key)
        return None if value is None else analyst.Typed(value, key.replace("_", " "), "EPRA")


NOVEMBER = Week(date(2026, 11, 27))
CYCLE = {"fuel_cycle_start": date(2026, 11, 15), "fuel_super_petrol": 226.96, "fuel_diesel": 227.76, "fuel_kerosene": 219.87}


def test_unchanged_pump_prices_are_one_sentence_with_the_cycle_dates():
    form = _Form(**CYCLE, fuel_super_petrol_prev=226.96, fuel_diesel_prev=227.76, fuel_kerosene_prev=219.87)
    block = fiw.inflation_drivers_block(None, form, NOVEMBER)
    assert block["body_md"] == (
        "EPRA left the maximum retail pump prices in Nairobi unchanged for the cycle from 15th November 2026 to 14th December 2026, "
        "with super petrol at Kshs 226.96, diesel at Kshs 227.76 and kerosene at Kshs 219.87 per litre.")
    assert figures(block)["fuel_diesel"] == "227.76"


def test_a_pump_price_that_moved_says_by_how_much_and_from_what():
    form = _Form(**CYCLE, fuel_super_petrol_prev=223.96, fuel_diesel_prev=227.76)
    text = fiw.inflation_drivers_block(None, form, NOVEMBER)["body_md"]
    assert text == ("EPRA's maximum retail pump prices in Nairobi for the cycle from 15th November 2026 to 14th December 2026 put "
                    "super petrol at Kshs 226.96 (up 1.3% from Kshs 223.96), diesel at Kshs 227.76 and kerosene at Kshs 219.87 per litre.")


def test_pump_prices_need_the_cycle_date_and_at_least_one_price():
    assert fiw.inflation_drivers_block(None, _Form(fuel_diesel=227.76), NOVEMBER) is None
    assert fiw.inflation_drivers_block(None, _Form(fuel_cycle_start=date(2026, 11, 15)), NOVEMBER) is None
    only = fiw.inflation_drivers_block(None, _Form(fuel_cycle_start=date(2026, 12, 15), fuel_diesel=227.76), NOVEMBER)
    assert only["body_md"].endswith("for the cycle from 15th December 2026 to 14th January 2027 put diesel at Kshs 227.76 per litre.")


def test_the_electricity_charge_says_how_it_moved_when_last_month_is_typed():
    block = fiw.inflation_drivers_block(None, _Form(electricity_charge=4.5567, electricity_charge_prev=4.1), NOVEMBER)
    assert block["body_md"] == "The electricity pass-through charge for November 2026 rose 11.1% to Kshs 4.6 per kWh (from Kshs 4.1)."
    alone = fiw.inflation_drivers_block(None, _Form(electricity_charge=4.5567), NOVEMBER)
    assert alone["body_md"] == "The electricity pass-through charge for November 2026 stood at Kshs 4.6 per kWh."
    flat = fiw.inflation_drivers_block(None, _Form(electricity_charge=4.1, electricity_charge_prev=4.1), NOVEMBER)
    assert flat["body_md"] == "The electricity pass-through charge for November 2026 was unchanged at Kshs 4.1 per kWh."


def test_brent_pump_prices_and_electricity_share_one_checked_block_in_that_order():
    brent = brent_prices.fetch_brent(date(2026, 11, 27), _brent_history(NOVEMBER_BRENT))
    block = fiw.inflation_drivers_block(brent, _Form(**CYCLE, electricity_charge=4.5567), NOVEMBER)
    sentences = block["body_md"].split(". ")
    assert sentences[0].startswith("Brent crude closed at") and "pump prices" in sentences[1] and "electricity" in sentences[2]
    assert [s["name"] for s in block["sources"]][0].startswith("Yahoo Finance") and len(block["sources"]) == 3


def test_the_draft_builds_the_drivers_from_the_form_even_when_brent_is_down(root):
    from cytonn_weekly.weekly import analyst

    analyst.save_form(wh.WEEK, {"fields": {"fuel_cycle_start": "2026-09-15", "fuel_super_petrol": "226.96",
                                           "electricity_charge": "4.5567"}}, root)
    by = blocks(build(root))
    assert "super petrol at Kshs 226.96 per litre" in by["inflation_drivers"]["body_md"]
    assert "electricity pass-through charge for October 2026 stood at Kshs 4.6 per kWh" in by["inflation_drivers"]["body_md"]


_REAL_INFLATION_WEEK = fiw.inflation_week


@pytest.fixture(autouse=True)
def _every_week_is_an_inflation_week(monkeypatch):
    """The tests are written on 2 October 2026, which is not the week before a monthly report."""
    monkeypatch.setattr(fiw, "inflation_week", lambda week: True)


def test_the_inflation_part_is_in_the_issue_the_week_before_the_monthly_report():
    assert _REAL_INFLATION_WEEK(Week(date(2026, 11, 27))) is True     # the monthly is done in the week to 4 December
    assert _REAL_INFLATION_WEEK(Week(date(2026, 11, 20))) is False
    assert _REAL_INFLATION_WEEK(Week(date(2026, 12, 4))) is False
    assert _REAL_INFLATION_WEEK(Week(date(2026, 10, 2))) is False
    assert _REAL_INFLATION_WEEK(Week(date(2026, 12, 25))) is True


def test_other_weeks_have_no_inflation_or_drivers_part(root, monkeypatch):
    monkeypatch.setattr(fiw, "inflation_week", _REAL_INFLATION_WEEK)
    brent = brent_prices.fetch_brent(date(2026, 10, 2), _brent_history([(date(2026, 9, 30), 70.0), (date(2026, 10, 2), 72.0)]))
    by = blocks(build(root, fetchers=fetchers(brent=lambda friday: brent)))
    assert "inflation_drivers" not in by and "inflation" not in by


# ---------------------------------------------------------------------------
# The MPC decision in the draft (the parser and the wording are tested in test_mpc.py)
# ---------------------------------------------------------------------------

def test_the_weeks_mpc_decision_opens_the_highlights_and_no_drafted_highlight_repeats_it(root):
    release = {"meeting": date(2026, 9, 30), "decision": "hold", "rate": 8.75, "previous_rate": None, "conclusion": "the stance remains appropriate",
               "next_meeting": "December 2026", "other_measures": False, "url": "https://cbk.example/mpc.pdf"}
    asked, told = [], {}

    def decided(start, end):
        asked.append((start, end))
        return {"release": release, "previous": {**release, "meeting": date(2026, 8, 11)}, "unread": []}

    def draft(briefs, target, **kwargs):
        told.update(kwargs["earlier"])
        return wh.no_draft(briefs, target, **kwargs)

    review = fiw.build_fixed_income_review(WEEK.ending, inputs=inputs.WeeklyInputs(WEEK, root), fetchers=fetchers(mpc=decided), draft=draft)
    order = [b["id"] for b in review.section["blocks"]]
    assert asked == [(WEEK.ending - timedelta(days=6), WEEK.ending)]
    assert order.index("shilling_pressure") < order.index("mpc") < order.index("outlook")
    assert "decided to maintain the Central Bank Rate (CBR) at 8.75%, unchanged from the August 2026 meeting." in review.section["summary"]
    assert "cbk.example/mpc.pdf" in told["urls"] and told["headings"][0].startswith("September 2026 Monetary Policy Committee")
    assert "mpc" not in blocks(build(root))
    down = build(root, fetchers=fetchers(mpc=lambda start, end: (_ for _ in ()).throw(ConnectionError("no route"))))
    assert "mpc" not in blocks(down) and any("CBK MPC press releases" in w for w in down.section["warnings"])


def test_a_week_with_no_bond_auction_says_which_days_would_count(root):
    asked = []
    empty = {**TBONDS, "auctions": []}
    review = build(root, fetchers=fetchers(tbonds=lambda start, end: asked.append((start, end)) or empty))
    line = next(w for w in review.section["warnings"] if w.startswith("No Treasury bond auction belongs to this week"))
    assert asked == [WEEK.value_date_window] and "here 3rd October 2026 to 9th October 2026" in line
    assert "One that settled earlier belongs to an earlier issue." in line
