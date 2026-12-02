"""The Monthly's Fixed Income section (periodic/monthly_fixed_income.py): the weekly builder's blocks for the Monthly's Friday,
less what the Monthly does not print, with the month's stubs in their places.  The weekly builder is a stand-in."""

from datetime import date

from cytonn_weekly.charts import store as chart_store
from cytonn_weekly.fixed_income import weekly as fiw
from cytonn_weekly.periodic import monthly_fixed_income as mfi
from cytonn_weekly.report_types import MONTHLY
from cytonn_weekly.review.blocks import supplied_block, unavailable_block

PERIOD = "Nov'2026"


def weekly_blocks():
    chart = {"kind": "chart", "id": "chart_tbill_yields", "chart_id": "tbill_yields", "title": "t", "caption": "c", "status": "not_drawn",
             "defects": [], "checks": {}, "origin": "store"}
    return [supplied_block("tbills", "T-bills", "text"), chart, unavailable_block("tbonds", "T-bonds", "r", "u"),
            supplied_block("bidding_range", "Bidding range", "x"), supplied_block("money_market", "Money market", "y"),
            supplied_block("highlight_monetary", "Highlight", "z"), supplied_block("outlook", "Outlook", "o")]


def ids(blocks):
    return [b["id"] for b in blocks]


def test_the_monthly_drops_the_bidding_range_and_the_drafted_highlights_and_keeps_the_rest():
    got = ids(mfi.assemble(weekly_blocks(), PERIOD))
    assert "bidding_range" not in got and "highlight_monetary" not in got
    for kept in ("tbills", "chart_tbill_yields", "tbonds", "money_market", "outlook"):
        assert kept in got


def test_the_months_stubs_sit_with_the_parts_they_belong_to():
    got = ids(mfi.assemble(weekly_blocks(), PERIOD))
    assert got.index("monthly_tbills") + 1 == got.index("tbills")
    assert got.index("chart_tbill_yields") < got.index("monthly_tbonds") < got.index("tbonds")
    assert got.index("secondary_market") + 1 == got.index("money_market") and got.index("monthly_tbonds") < got.index("secondary_market")
    assert got[-3:] == ["monthly_inflation", "mpc_note", "notable_highlights"]


def test_every_stub_says_why_and_what_would_unblock_it_and_none_is_filled_in():
    for block in mfi.stubs(PERIOD).values():
        assert block["kind"] == "unavailable" and block["reason"] and block["unblock"]
    assert "November 2026" in mfi.stubs(PERIOD)["monthly_inflation"]["title"]


def test_a_weekly_with_no_money_market_still_gets_every_stub():
    blocks = [supplied_block("tbills", "T-bills", "text")]
    got = ids(mfi.assemble(blocks, PERIOD))
    assert len(set(got)) == len(got) and {"monthly_tbills", "monthly_tbonds", "secondary_market", "mpc_note"} <= set(got)


def _weekly_review(calls):
    def build(**kwargs):
        calls.append(kwargs)
        content = {"section": "fixed_income", "title": "Fixed Income", "week_ending": kwargs["week_ending"].isoformat(),
                   "week_start": "2026-11-28", "week_end": "2026-12-04", "blocks": fiw.numbered(weekly_blocks()[:1] + weekly_blocks()[3:5]),
                   "pieces_found": 0, "pieces_expected": 2, "shortfall": 2, "warnings": ["a weekly warning"], "notices": [],
                   "chart_notes": [], "chart_reference": None, "chart_after": {}, "summary": ""}
        review = fiw.build_review(content, fiw.check_section(content))
        chart_store.attach(review, {"tbill_yields": {"png": b"png", "json": b"{}"}})
        return review
    return build


def test_the_review_is_the_weekly_for_the_friday_before_the_monthly_goes_out():
    calls = []
    review = mfi.build_monthly_fixed_income_review(PERIOD, weekly_build=_weekly_review(calls))
    assert calls[0]["week_ending"] == date(2026, 12, 4) and calls[0]["tbill_chart"] is True and calls[0]["draft"] is mfi.no_highlights
    assert review.report_type == MONTHLY and review.period == PERIOD
    content = review.section
    assert content["report_type"] == MONTHLY and content["period"] == PERIOD and content["period_end"] == "2026-11-30"
    assert content["pieces_expected"] == 0 and content["warnings"][0].startswith("The Monthly's weekly parts are those of the week ending")
    assert "a weekly warning" in content["warnings"]
    assert "bidding_range" not in ids(content["blocks"]) and "monthly_tbills" in ids(content["blocks"])
    assert getattr(review, chart_store._FILES) == {"tbill_yields": {"png": b"png", "json": b"{}"}}      # the weekly's charts come along


def test_no_highlights_calls_no_model_and_finds_nothing():
    got = mfi.no_highlights([], 2, window=(date(2026, 11, 28), date(2026, 12, 4)))
    assert got["pieces"] == [] and got["shortfall"] == 0 and got["week_end"] == "2026-12-04"
