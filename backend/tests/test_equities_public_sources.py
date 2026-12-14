from __future__ import annotations

from datetime import date, timedelta

import pytest

import test_weekly_equities as eq
import weekly_helpers as wh
from cytonn_weekly.equities import etf_prices, printed
from cytonn_weekly.equities import weekly as eqw
from cytonn_weekly.weekly import inputs, kcb, nse_price_list, previous_issue
from cytonn_weekly.weekly.week import Week

FRIDAY, LAST = date(2026, 12, 11), date(2026, 12, 4)
WEEK = Week(FRIDAY)
# VWAPs read by OCR from NSE's own lists of the two Fridays (2026-12-14); #49.2026 prints the changes they give.
PRICES = {
    FRIDAY: {"EQTY": 95.5, "KCB": 88.0, "COOP": 36.55, "BAMB": 54.0, "ABSA": 31.1, "SCBK": 329.0, "DTBK": 180.0, "NCBA": 88.75,
             "STANBIC": 270.25, "SCOM": 33.65, "EABL": 277.25, "BAT": 491.75, "WSAB": 13.0},
    LAST: {"EQTY": 94.75, "KCB": 87.25, "COOP": 36.5, "BAMB": 54.0, "ABSA": 30.1, "SCBK": 329.75, "DTBK": 180.75, "NCBA": 89.75,
           "STANBIC": 271.0, "SCOM": 32.85, "EABL": 275.5, "BAT": 480.5},
}
BOXES = {FRIDAY: {"nasi": 234.52, "nse_20": 4097.26, "nse_25": 6624.97, "nse_10": 2580.91, "banking": 276.68},
         LAST: {"nasi": 231.74, "nse_20": 4078.02, "nse_25": 6568.47, "nse_10": 2553.75, "banking": 275.52}}
# The turnover sentences of five published issues (cytonnreport.com ids 898 to 902), as printed, slips included: the 6 December
# issue says net selling where its figure is the net buying total, and another figure for 2025.
TAIL = {
    date(2026, 12, 4): "increased by 27.9% to USD 36.5 mn from USD 28.5 mn recorded the previous week, taking the YTD total turnover to USD "
                       "4,441.3 mn. Foreign investors remained net sellers with a net selling position of USD 3.0 mn, from a net selling "
                       "position of USD 5.7 mn recorded the previous week, taking the YTD foreign net selling position to USD 610.4 mn, "
                       "compared to a net selling position of USD 69.6 mn recorded in 2025.",
    date(2026, 11, 27): "increased by 1.9% to USD 28.5 mn from USD 28.0 mn recorded the previous week, taking the YTD total turnover to USD "
                        "4,404.8 mn. Foreign investors remained net sellers for the third consecutive week with a net selling position of "
                        "USD 5.7 mn, from a net selling position of USD 1.2 mn recorded the previous week, taking the YTD foreign net "
                        "buying position to USD 613.4 mn, compared to a net selling position of USD 92.9 mn recorded in 2025.",
    date(2026, 11, 20): "decreased by 9.7% to USD 28.0 mn from USD 31.0 mn recorded the previous week, taking the YTD total turnover to USD "
                        "4,376.3 mn. Foreign investors became net sellers for the second consecutive week with a net selling position of "
                        "USD 1.2 mn, from a net selling position of USD 2.4 mn recorded the previous week, taking the YTD foreign net "
                        "buying position to USD 619.1 mn, compared to a net selling position of USD 92.9 mn recorded in 2025.",
    date(2026, 11, 13): "decreased by 96.3% to USD 31.0 mn from USD 846.7 mn recorded the previous week, taking the YTD total turnover to "
                        "USD 4,348.3 mn. Foreign investors became net sellers for the first time in two weeks with a net selling position "
                        "of USD 2.4 mn, from a net buying position of USD 820.2 mn recorded the previous week, taking the YTD foreign net "
                        "buying position to USD 620.3 mn, compared to a net selling position of USD 92.9 mn recorded in 2025.",
}
CSV = (b"date,etf,etf_name,nse_code,isin,currency,nav_per_unit,previous_nav_per_unit,nav_change,nav_change_pct,vwap,vwap_change_pct,"
       b"premium_discount_pct,units_in_issue,net_assets,volume\n"
       b'2026-12-11,wsa-banking-index-etf,"WSA Banking Index ETF",WSAB.E0000,KE9940002216,KES,10.0867,10.0451,0.0416,0.4141,13.00,0.3861,28.8826,,,\n'
       b'2026-12-10,wsa-banking-index-etf,"WSA Banking Index ETF",WSAB.E0000,KE9940002216,KES,10.0451,10.0952,-0.0501,-0.4963,12.95,-51.3158,28.9186,,,\n'
       b'2026-12-07,wsa-banking-index-etf,"WSA Banking Index ETF",WSAB.E0000,KE9940002216,KES,10.1247,10.0000,0.1247,1.2470,32.40,,220.0095,,,\n')


def issue(friday, tail=None, monthly=False):
    first = "<p>During the month, equities turnover increased by 121.4% to USD 1.0 mn, taking the YTD total turnover to USD 1.0 mn.</p>" if monthly else ""
    body = f"{first}<p>During the week, equities turnover {tail or TAIL[friday]}</p>"
    return previous_issue.Issue(friday.toordinal(), friday + timedelta(days=2), {"equities": {"name": "Equities", "body": body, "summary": ""}})


def published_by(day, ref=None, issues=None):
    """As the real lookup answers: the newest issue published on or before ``day``."""
    found = [i for i in (issues or [issue(f, monthly=f == LAST) for f in TAIL]) if i.published <= day]
    if not found:
        raise LookupError("no issue")
    return max(found, key=lambda i: i.published)


def fetchers(**over):
    def read_box(pdf, cache_dir=None, engine=None):
        day = date.fromisoformat(pdf.decode())
        return nse_price_list.IndexBox(day, {**BOXES[day], "equity_turnover": 0.0}, PRICES[day])

    def price_list(day):
        if day not in BOXES:
            raise LookupError("no list")
        return day.isoformat().encode()

    rates = {FRIDAY - timedelta(days=n): 130.0 for n in range(14)}
    base = dict(usd_rates=lambda: rates, price_list=price_list, read_box=read_box, previous_issue=published_by,
                etf_prices=lambda: etf_prices.parse_prices(CSV))
    return eq.fetchers({}, **{**base, **over})


class DailyReports(inputs.WeeklyInputs):
    daily: dict = {}

    @property
    def kcb_daily(self):
        return self.daily


def build(root, flows=None, turnover=None, **over):
    """The week of 11 December 2026 with no workbook and nothing typed; ``flows`` and ``turnover`` are invented KES per day."""
    given = DailyReports(WEEK, root)
    if flows is not None or turnover is not None:
        days = [FRIDAY - timedelta(days=n) for n in range(5)]
        given.daily = {d: kcb.KcbReport("daily", d, d, {"net_flows": {"current": flows}} if flows is not None else {},
                                                       equities_turnover=turnover) for d in days}
    review = eqw.build_equities_weekly_review(FRIDAY, inputs=given, draft=wh.no_draft, today=date(2026, 12, 14), fetchers=fetchers(**over))
    return review, eq.blocks(review)


# ---------------------------------------------------------------------------
# Gainers and losers from the NSE price lists
# ---------------------------------------------------------------------------

def test_the_price_lists_give_the_movers_49_prints_without_a_workbook(tmp_path):
    review, by = build(tmp_path)
    assert by["large_caps"]["body_md"] == (
        "The week-on-week equities market performance was mainly driven by gains recorded by large-cap stocks such as ABSA, Safaricom and "
        "British American Tobacco of 3.3%, 2.4% and 2.3% respectively. The performance was however weighed down by losses recorded by "
        "large-cap stocks such as NCBA, Diamond Trust Bank of Kenya and Stanbic of 1.1%, 0.4% and 0.3% respectively.")
    assert by["banking"]["body_md"] == (
        "During the week, the banking sector index increased by 0.4% to 276.7 from the 275.5 recorded the previous week. This is attributable "
        "to gains recorded by large cap stocks such as ABSA, KCB and Equity of 3.3%, 0.9% and 0.8% respectively. The performance was however "
        "weighed down by losses recorded by large-cap stocks such as NCBA, Diamond Trust Bank of Kenya and Stanbic of 1.1%, 0.4% and 0.3% "
        "respectively.")
    # one OCR reading is never passed as checked: the analyst is told which list to open
    moves = eq.items(review, "Market Performance: large-cap movers:")
    assert {i.status for i in moves} == {"flagged"} and "04-DEC-26.pdf" in str(moves[0].detail) + str(by["large_caps"])


def test_a_share_one_list_does_not_give_is_left_out_by_name(tmp_path, monkeypatch):
    monkeypatch.setitem(PRICES, LAST, {t: v for t, v in PRICES[LAST].items() if t != "ABSA"})
    _, by = build(tmp_path)
    assert "such as Safaricom, British American Tobacco and KCB of 2.4%" in by["large_caps"]["body_md"]
    assert any("did not give its price on both days: ABSA." in n for n in by["large_caps"]["notes"])


def test_a_workbook_not_updated_for_the_week_falls_back_to_the_lists(tmp_path):
    inputs.store(WEEK, "equities_workbook", wh.equities_workbook_bytes(), "Equities.xlsx", tmp_path)   # its columns are October's
    _, by = build(tmp_path)
    assert "such as ABSA, Safaricom" in by["large_caps"]["body_md"]
    assert by["large_caps"]["notes"][0].startswith("The uploaded equities workbook is for the week ending 2 Oct 2026")


# ---------------------------------------------------------------------------
# Running totals and the streak from the published issues
# ---------------------------------------------------------------------------

def test_the_turnover_total_goes_on_from_last_weeks_issue_and_is_flagged(tmp_path):
    review, by = build(tmp_path, turnover=1_201_200_000.0)       # 5 x 1,201.2 / 130 = USD 46.2 mn
    assert by["turnover"]["body_md"].endswith("taking the YTD total turnover to USD 4,487.5 mn.")
    item = eq.items(review, "Market Performance: equities turnover: Year-to-date")[0]
    assert item.status == "flagged" and "can be 0.1 away" in item.detail[0].message


def test_the_foreign_sentence_is_finished_from_the_published_issues(tmp_path):
    review, by = build(tmp_path, flows=-241_800_000.0)           # 5 x -241.8 / 130 = USD -9.3 mn
    assert by["foreign"]["body_md"] == (
        "Foreign investors remained net sellers for the fifth consecutive week with a net selling position of USD 9.3 mn, from a net selling "
        "position of USD 3.0 mn recorded the previous week, taking the YTD foreign net buying position to USD 601.1 mn, compared to a net "
        "selling position of USD 92.9 mn recorded in 2025.")
    said = " ".join(str(d.message) for i in eq.items(review, "Market Performance: foreign") for d in i.detail or [])
    assert "prints a running total of -610.4" in said and "-69.6" in said      # both slips are shown, not copied


def test_a_change_of_direction_counts_the_run_it_ends(tmp_path):
    _, by = build(tmp_path, flows=241_800_000.0)
    assert by["foreign"]["body_md"].startswith("Foreign investors became net buyers for the first time in five weeks with a net buying position")


def test_no_issue_for_last_week_leaves_the_totals_out(tmp_path):
    _, by = build(tmp_path, flows=-241_800_000.0, turnover=1_201_200_000.0,
                  previous_issue=lambda day, ref: issue(date(2026, 11, 27)))          # last week's issue is not out
    assert by["foreign"]["body_md"] == "During the week, foreign investors recorded a net selling position of USD 9.3 mn."
    assert "YTD" not in by["turnover"]["body_md"]


def test_the_running_totals_are_not_carried_into_a_new_year(tmp_path):
    # 1 January was a holiday, so the week before the 8th closed on 31 December: its total is the old year's
    january = Week(date(2027, 1, 8))
    past = printed.PastIssues(january.previous_friday, issue(january.previous_friday, TAIL[LAST]), lambda day: None)
    market = eqw.Market(week=january, inputs=None, bulletin=None, rates={}, boxes={}, year_open_day=None, afx=None, typed_indices=None, past=past)
    assert past.at(0).turnover_ytd == 4441.3
    assert eqw._ytd_from_issues(market, eqw.Figures(), "turnover_ytd", "x", "turnover", {}, None) == ""


# ---------------------------------------------------------------------------
# The banking ETF
# ---------------------------------------------------------------------------

def test_the_etf_paragraph_gives_the_premiums_49_prints(tmp_path):
    review, by = build(tmp_path)
    assert by["etf"]["body_md"] == (
        "On 7th December 2026, the units of the WSA Banking Index ETF (WSAB.E0000) recorded a volume-weighted average price (VWAP) of Kshs 32.4 "
        "against a Net Asset Value (NAV) of Kshs 10.12, representing a premium of 220.0%. By 11th December 2026, the VWAP had declined to "
        "Kshs 13.0, while NAV stood at Kshs 10.09, narrowing the premium to 28.9%.")
    assert {i.status for i in eq.items(review, "WSA Banking Index ETF")} <= {"clean", "matched", "verified"}


@pytest.mark.parametrize("over", [{"etf_prices": lambda: {}}, {"etf_prices": eq._down}])
def test_no_etf_figures_means_no_etf_part(tmp_path, over):
    assert "etf" not in build(tmp_path, **over)[1]


def test_the_list_disagreeing_with_the_manager_is_flagged(tmp_path, monkeypatch):
    monkeypatch.setitem(PRICES, FRIDAY, {**PRICES[FRIDAY], "WSAB": 14.0})
    review, _ = build(tmp_path)
    assert any(i.status == "flagged" for i in eq.items(review, "WSA Banking Index ETF"))


def test_a_file_that_is_not_the_managers_is_refused():
    with pytest.raises(ValueError, match="columns"):
        etf_prices.parse_prices(b"<html>not found</html>")


# ---------------------------------------------------------------------------
# The price reader, and the summary
# ---------------------------------------------------------------------------

def test_a_misread_name_is_still_found_but_another_bank_is_never_taken_for_kcb():
    def row(y, name, price):
        return [(450, y, 750, y + 28, name), (1675, y, 1732, y + 28, price), (1886, y, 1942, y + 28, "1.00")]

    words = [(1471, 340, 1527, 360, "LOW"), (1622, 340, 1688, 360, "VWAP"), (1791, 340, 1888, 360, "PREVIOUS"),
             *row(400, "17.00 Scfaricorm Plc Ord 0.05", "33.65"), *row(440, "28.75 BK Group Plc Ord 0.80", "61.75"),
             *row(480, "15.00AB5A Bank Kenya Plc Ord 0.50", "31.10")]
    band = nse_price_list.vwap_band(words)

    class Page:   # the enlarged column: the same words, as the engine would place them
        def __getitem__(self, at):
            self.top, self.left = at[0].start, at[1].start
            return self

    page = Page()
    second = {"31.10": "37.10"}                                  # ABSA's second reading disagrees
    engine = lambda crop: [((x0 - page.left) * 2, (y0 - page.top) * 2, (x1 - page.left) * 2, (y1 - page.top) * 2, second.get(t, t))   # noqa: E731
                           for x0, y0, x1, y1, t in words if band[0] < (x0 + x1) / 2 < band[1]]
    enlarge, nse_price_list._enlarge = nse_price_list._enlarge, lambda image, scale: image
    try:
        prices, problems = nse_price_list.read_prices(page, words, band, engine)
    finally:
        nse_price_list._enlarge = enlarge
    assert prices == {"SCOM": 33.65}
    assert problems == ["ABSA price: OCR readings disagree (31.1, 37.1); left out"]


def test_the_summary_pairs_the_paragraphs_as_49_does(tmp_path):
    review, by = build(tmp_path, flows=-241_800_000.0, turnover=1_201_200_000.0)
    assert review.section["summary"].split("\n\n") == [
        by["indices"]["body_md"] + " " + by["large_caps"]["body_md"], by["banking"]["body_md"],
        by["turnover"]["body_md"] + " " + by["foreign"]["body_md"], by["etf"]["body_md"]]
