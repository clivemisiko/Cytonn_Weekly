from urllib.parse import unquote
import io
from datetime import date, timedelta

import docx
from docx.oxml.ns import qn

from cytonn_weekly.fixed_income import tbill_notice as tb
from cytonn_weekly.fixed_income import weekly as fiw
from cytonn_weekly.weekly.week import week_for

CPI_NOV = {"month": "2026-11-01", "total": {"yy_pct": 7.6}}
WEEK = week_for(date(2026, 12, 4))


def _row(tenor, offered, bids, accepted, comp, non, redeemed, market, avg, prior, due):
    return dict(tenor=tenor, error=None, offered_kes_m=offered, bids_kes_m=bids, accepted_kes_m=accepted, competitive_kes_m=comp,
                noncompetitive_kes_m=non, redemptions_kes_m=redeemed, market_rate_pct=market, avg_rate_pct=avg,
                prior_avg_rate_pct=prior, due_date=due, offered_kes_bn=offered / 1000, bids_kes_bn=bids / 1000)


NOW = {"kind": "tbill", "value_date": "2026-12-07", "url": "https://cbk.test/tb.pdf", "error": None, "rows": [
    _row("91-day", 8000.0, 39945.5, 39945.5, 32442.0, 7503.5, 29825.0, 8.7523, 8.7523, 8.7503, "08/03/2027"),
    _row("182-day", 10000.0, 3150.9, 3142.3, 957.9, 2184.4, 6740.4, 8.8142, 8.8142, 8.8242, "07/06/2027"),
    _row("364-day", 10000.0, 7651.8, 7651.8, 4442.0, 3209.8, 19520.3, 8.9842, 8.9842, 8.9862, "06/12/2027")]}
PREV = {"kind": "tbill", "value_date": "2026-11-30", "url": "https://cbk.test/tb0.pdf", "error": None, "rows": [
    _row("91-day", 8000.0, 33635.0, 33635.0, 0, 0, 0, 8.7503, 8.7503, 8.75, "01/03/2027"),
    _row("182-day", 10000.0, 6780.0, 6780.0, 0, 0, 0, 8.8242, 8.8242, 8.82, "01/06/2027"),
    _row("364-day", 10000.0, 7620.0, 7620.0, 0, 0, 0, 8.9862, 8.9862, 8.99, "29/11/2027")]}


def test_the_text_reads_as_the_t_bill_file_does():
    n = tb.build_notice(NOW, PREV, CPI_NOV, 18)
    assert n["paragraphs"] == [
        "This week, T-bills were oversubscribed for the eighteenth consecutive week, with the overall subscription rate coming in at "
        "181.2%, higher than the subscription rate of 171.6% recorded the previous week.",
        "Investors' preference for the shorter 91-day paper persisted, with the paper receiving bids worth Kshs 39.9 bn against the "
        "offered Kshs 8.0 bn, translating to a subscription rate of 499.3%, higher than the subscription rate of 420.4% recorded "
        "the previous week.",
        "The subscription rate for the 182-day paper decreased to 31.5% from 67.8% recorded the previous week, while that of the "
        "364-day paper increased to 76.5% from 76.2% recorded the previous week.",
        "The government accepted a total of Kshs 50.74 bn worth of bids out of Kshs 50.75 bn bids received, translating to an "
        "acceptance rate of 99.98%.",
        "The yields on the government papers showed a mixed performance, with the yield on the 91-day paper increasing by 0.2 bps to "
        "remain relatively unchanged at 8.75%. The yields on the 182-day paper however, decreased the most by 1.0 bps to 8.81% from "
        "8.82% recorded the previous week, while the yields on the 364-day paper decreased by 0.2 bps to 8.98% from 8.99% recorded "
        "the previous week."]


def test_the_table_reads_as_the_t_bill_file_does():
    g = {r[0]: r[1:] for r in tb.build_notice(NOW, PREV, CPI_NOV, 18)["grid"]}
    n = tb.build_notice(NOW, PREV, CPI_NOV, 18)["grid"]
    assert n[0] == ["7-Dec-26", "91-day", "182-day", "364-day", "Totals"] and n[1] == ["", "8-Mar-27", "7-Jun-27", "6-Dec-27", ""]
    assert g["Amount offered (Kshs Mn)"] == ["8,000.0", "10,000.0", "10,000.0", "28,000.0"]
    assert g["Subscription rate (%)"] == ["499.3%", "31.5%", "76.5%", "181.2%"]
    assert g["Amount accepted"] == ["39,945.5", "3,142.3", "7,651.8", "50,739.6"]
    assert g["Acceptance rate (%)"] == ["100.0%", "99.7%", "100.0%", "99.98%"]
    assert g["Rollover/Redemptions"] == ["29,825.0", "6,740.4", "19,520.3", "56,085.7"]
    assert g["New Borrowing/(Net Repayment)"] == ["10,120.5", "(3,598.1)", "(11,868.5)", "(5,346.1)"]
    assert g["Weighted Average rate of accepted bids"] == ["8.75%", "8.81%", "8.98%", ""]
    assert g["Previous Market weighted average rate"] == ["8.75%", "8.82%", "8.99%", ""]
    assert g["Inflation (November 2026)"] == ["7.6%", "7.6%", "7.6%", ""] and g["Real Return"] == ["1.2%", "1.2%", "1.4%", ""]


def test_when_both_papers_fell_the_two_are_worded_together():
    rows = [dict(r) for r in NOW["rows"]]
    prev = [dict(r) for r in PREV["rows"]]
    prev[2]["bids_kes_m"] = 9000.0
    n = tb.build_notice({**NOW, "rows": rows}, {**PREV, "rows": prev}, CPI_NOV, 2)
    assert n["paragraphs"][2] == ("The subscription rates for the 182-day and 364-day papers decreased to 31.5% and 76.5%, from "
                                  "67.8% and 90.0%, recorded the previous week, respectively.")


def test_yields_that_all_moved_one_way_and_a_zero_move_keep_the_published_wording():
    rows = [dict(r) for r in NOW["rows"]]
    for r, prior in zip(rows, (8.7623, 8.8342, 8.9942)):
        r["prior_avg_rate_pct"] = prior
    text = tb.yields_paragraph(rows)
    assert text.startswith("The yields on the government papers declined, with the yield on the ") and "the most by" in text
    rows[0]["prior_avg_rate_pct"] = rows[0]["avg_rate_pct"]
    assert "was unchanged at 8.75%" in tb.yields_paragraph(rows)


def test_a_week_that_is_not_oversubscribed_says_so_without_a_run():
    rows = [dict(r, bids_kes_m=r["offered_kes_m"] * 0.5, accepted_kes_m=r["offered_kes_m"] * 0.5) for r in NOW["rows"]]
    n = tb.build_notice({**NOW, "rows": rows}, PREV, CPI_NOV, None)
    assert n["paragraphs"][0].startswith("This week, T-bills were undersubscribed, with the overall")


def _tb(value_date, bids):
    rows = [{"tenor": t, "bids_kes_bn": bids / 3, "offered_kes_bn": 10.0 / 3, "error": None} for t in fiw.TENORS]
    return {"kind": "tbill", "value_date": value_date.isoformat(), "error": None, "rows": rows}


def test_the_week_is_fetched_with_its_previous_week_and_the_run_is_counted(tmp_path):
    history = {"auctions": [_tb(week_for(date(2026, 12, 4) - timedelta(weeks=n)).value_date_window[0] + timedelta(days=1), 15 if n < 5 else 9)
                            for n in range(0, 8)]}
    fetchers = fiw.Fetchers(tbill_results=lambda start, end, folder: {"auctions": [NOW, PREV]}, cpi=lambda month: CPI_NOV,
                            tbill_streak=lambda start, end, folder: history)
    got = tb.build_notices(date(2026, 12, 4), tmp_path, fetchers)
    assert got["warnings"] == [] and len(got["notices"]) == 1
    assert "for the fifth consecutive week" in got["notices"][0]["paragraphs"][0]
    empty = fiw.Fetchers(tbill_results=lambda start, end, folder: {"auctions": []}, cpi=lambda month: CPI_NOV)
    assert "no T-bill auction result" in tb.build_notices(date(2026, 12, 4), tmp_path, empty)["warnings"][0]


def test_the_word_file_is_the_blue_table_then_the_green_one_with_the_dates_row_in_bold():
    n = tb.build_notice(NOW, PREV, CPI_NOV, 18)
    d = docx.Document(io.BytesIO(tb.write_docx(n)))
    assert d.paragraphs[0].text == "T-bill Performance" and len(d.tables) == 2 and 'w:type="page"' in d.element.body.xml
    blue, green = d.tables
    fill = lambda t, i: (lambda s: s.get(qn("w:fill")) if s is not None else None)(t.rows[i].cells[0]._tc.tcPr.find(qn("w:shd")))
    assert fill(blue, 0) == "0070C0" and fill(green, 0) == "006C5B" and fill(blue, 5) == "0070C0" and fill(green, 5) == "FFFF00"
    assert blue.rows[1].cells[1].paragraphs[0].runs[0].bold and tb.filename(n) == "Tbill performance 07.12.2026.docx"


def test_the_job_routes_serve_the_t_bill_notice_and_its_word_file(tmp_path):
    from notice_helpers import run_job
    from fastapi.testclient import TestClient
    from api.main import create_app
    fetchers = fiw.Fetchers(tbill_results=lambda start, end, folder: {"auctions": [NOW, PREV]}, cpi=lambda month: CPI_NOV,
                            tbill_streak=lambda start, end, folder: {"auctions": []})
    client = TestClient(create_app(db_path=tmp_path / "app.db", inputs_root=tmp_path / "inputs", fi_fetchers=fetchers))
    job = run_job(client, "tbill", "2026-12-04")
    assert job["status"] == "done" and [n["value_date"] for n in job["result"]["notices"]] == ["2026-12-07"]
    r = client.get(job["result"]["notices"][0]["docx_url"])
    assert r.status_code == 200 and "Tbill performance 07.12.2026.docx" in unquote(r.headers["content-disposition"])
    assert docx.Document(io.BytesIO(r.content)).paragraphs[0].text == "T-bill Performance"
