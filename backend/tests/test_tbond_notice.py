from urllib.parse import unquote
import io
from datetime import date

import docx
from docx.oxml.ns import qn

from cytonn_weekly.fixed_income import tbond_notice as tn
from cytonn_weekly.fixed_income import weekly as fiw

CPI_NOV = {"month": "2026-11-01", "total": {"yy_pct": 7.6}}
CPI_SEP = {"month": "2026-09-01", "total": {"yy_pct": 7.3}}


def _row(issue, **over):
    base = dict(issue=issue, error=None, due_date="5-Feb-35", bids_kes_m=57649.7, accepted_kes_m=45644.2, competitive_kes_m=33359.9,
                noncompetitive_kes_m=12284.3, market_rate_pct=12.77, avg_rate_pct=12.77, coupon_pct=12.8, price=104.0,
                years_to_maturity=8.2)
    return {**base, **over}


DEC = {"kind": "primary", "value_date": "2026-12-14", "url": "https://cbk.test/dec.pdf", "error": None, "total_offered_kes_m": 30000.0,
       "redemptions_kes_m": 0.0, "source_securities": None, "rows": [_row("FXD1/2020/015")]}
NOV = {"kind": "switch", "value_date": "2026-11-11", "url": "https://cbk.test/nov.pdf", "error": None, "total_offered_kes_m": 10000.0,
       "redemptions_kes_m": None,
       "source_securities": "T-BILL ISSUE NO. 2696/091, 2657/182 and 2585/364 AND T-BOND ISSUE NO. FXD1/2023/005",
       "rows": [_row("FXD4/2019/010", due_date="12-Nov-2029", bids_kes_m=3785.8, accepted_kes_m=3785.8, competitive_kes_m=843.3,
                     noncompetitive_kes_m=2942.5, market_rate_pct=11.2, avg_rate_pct=11.2, coupon_pct=12.3, price=108.6,
                     years_to_maturity=3.0)]}
HISTORY = {"auctions": [{"kind": "primary", "value_date": "2026-06-15", "url": "x", "error": None,
                         "rows": [{"issue": "FXD1/2020/015", "avg_rate_pct": 13.3, "years_to_maturity": 8.6, "error": None}]}]}


def test_the_reopening_reads_as_the_december_file_does():
    n = tn.build_notice(DEC, CPI_NOV, HISTORY)
    assert n["paragraphs"][0] == (
        "During the week, the Central Bank of Kenya released the auction results for the fifteen-year treasury bond FXD1/2020/015, "
        "with a tenor to maturity of 8.2 years and a fixed coupon rate of 12.8%. The bond was oversubscribed, with the overall "
        "subscription rate coming in at 192.2%, receiving bids worth Kshs 57.6 bn against the offered Kshs 30.0 bn.")
    assert n["paragraphs"][1] == (
        "The government accepted bids worth Kshs 45.6 bn, translating to an acceptance rate of 79.2%. The weighted average yield for "
        "the accepted bids for the FXD1/2020/015 came in at 12.8%. Notably, the 12.8% yield on FXD1/2020/015 was lower than the "
        "13.3% recorded at its last reopening in June 2026.")
    assert n["paragraphs"][2] == (
        "With the inflation rate at 7.6% as of November 2026, the real return of the FXD1/2020/015 is 5.2%. Given the 10.0% "
        "withholding tax on the bonds, the tax equivalent yield for shorter term bonds with 15.0% withholding tax is 13.5% for the FXD1/2020/015.")
    g = {r[0]: r[1:] for r in n["grid"]}
    assert n["grid"][0] == ["14-Dec-26", "FXD1/2020/015", "Totals"]
    assert g["Due Date"] == ["5-Feb-35", ""] and g["Amount offered (Kshs Mn)"] == ["30,000.0", "30,000.0"]
    assert g["Bids received (Kshs Mn)"] == ["57,649.7", "57,649.7"] and g["Acceptance rate (%)"] == ["79.2%", "79.2%"]
    assert g["Rollover/Redemptions"] == ["0.0", "0.0"] and g["New Borrowing/(Net Repayment)"] == ["45,644.2", "45,644.2"]
    assert g["Price"] == ["104.0", ""] and g["Inflation (November 2026)"] == ["7.6%", ""] and g["Real Return"] == ["5.2%", ""]
    assert n["warnings"] == []


def test_the_switch_reads_as_the_november_file_does_with_the_yield_for_the_tax_equivalent():
    n = tn.build_notice(NOV, CPI_SEP, None)
    assert n["paragraphs"][0].startswith(
        "During the week, the Central Bank of Kenya released the auction results for the switch of treasury bonds from T-Bills "
        "2696/091, 2657/182 and 2585/364, and FXD1/2023/005 to FXD4/2019/010, with a tenor to maturity of 3.0 years and a fixed "
        "coupon rate of 12.3%. The bond was undersubscribed, with the overall subscription rate coming in at 37.9%, receiving bids "
        "worth Kshs 3.8 bn against the offered Kshs 10.0 bn.")
    assert n["paragraphs"][1] == (
        "The government accepted all bids worth Kshs 3.8 bn, translating to an acceptance rate of 100.0%. Non-competitive bids "
        "accounted for 77.7% of the accepted amount at Kshs 2.9 bn, with competitive bids at Kshs 843.3 mn. The weighted average "
        "yield for the accepted bids for the FXD4/2019/010 came in at 11.2%, below the 12.3% coupon, with the bond priced at a "
        "premium of Kshs 108.6 per Kshs 100.")
    assert n["paragraphs"][2].startswith("With the inflation rate at 7.3% as of September 2026, the real return of the FXD4/2019/010 was 3.9%.")
    assert "Notably" not in " ".join(n["paragraphs"]) and "re-opened" not in " ".join(n["paragraphs"])
    assert dict((r[0], r[1]) for r in n["grid"])["Rollover/Redemptions"] == "0.0"


def test_a_new_issue_has_neither_the_tenor_to_maturity_nor_the_notably_line():
    row = _row("FXD1/2026/010", years_to_maturity=None)
    n = tn.build_notice({**DEC, "rows": [row]}, CPI_NOV, HISTORY)
    text = " ".join(n["paragraphs"])
    assert "tenor to maturity" not in text and "Notably" not in text and "re-opened" not in text
    assert "the ten-year treasury bond FXD1/2026/010, with a fixed coupon rate of 12.8%" in text


def test_a_missing_inflation_rate_leaves_out_the_returns_and_says_so():
    n = tn.build_notice(DEC, None, None)
    assert len(n["paragraphs"]) == 2 and n["warnings"] and n["grid"][-1][0] == "Price"


def test_two_bonds_in_one_auction_share_the_offer_and_total_the_columns():
    rows = [_row("FXD1/2022/010", bids_kes_m=100.0, accepted_kes_m=50.0, competitive_kes_m=40.0, noncompetitive_kes_m=10.0, years_to_maturity=None),
            _row("FXD1/2021/020", bids_kes_m=300.0, accepted_kes_m=150.0, competitive_kes_m=100.0, noncompetitive_kes_m=50.0, years_to_maturity=None)]
    n = tn.build_notice({**DEC, "rows": rows}, CPI_NOV, None)
    g = {r[0]: r[1:] for r in n["grid"]}
    assert n["grid"][0] == ["14-Dec-26", "FXD1/2022/010", "FXD1/2021/020", "Totals"]
    assert g["Amount offered (Kshs Mn)"] == ["", "", "30,000.0"] and g["Bids received (Kshs Mn)"] == ["100.0", "300.0", "400.0"]
    assert g["Amount accepted"][-1] == "200.0" and "the ten-year and twenty-year treasury bonds" in n["paragraphs"][0]


def test_the_notices_of_a_week_are_one_per_primary_or_switch_auction(tmp_path):
    tap = {**DEC, "kind": "tap", "value_date": "2026-12-10"}
    fetchers = fiw.Fetchers(tbonds=lambda start, end: {"auctions": [DEC, tap, NOV]},
                            cpi=lambda month: CPI_NOV, tbond_history=lambda start, end, folder: HISTORY)
    got = tn.build_notices(date(2026, 12, 11), tmp_path, fetchers)
    assert [n["value_date"] for n in got["notices"]] == ["2026-11-11", "2026-12-14"] or [n["value_date"] for n in got["notices"]] == ["2026-12-14", "2026-11-11"]
    assert any("tap sale" in w for w in got["warnings"])


def test_the_word_file_has_the_blue_table_then_the_green_one_on_the_next_page():
    n = tn.build_notice(DEC, CPI_NOV, HISTORY)
    d = docx.Document(io.BytesIO(tn.write_docx(n)))
    assert d.paragraphs[0].text == "T-Bond Auction Results"
    blue, green = d.tables

    def fills(t):
        return [(r.cells[0].text, (r.cells[0]._tc.tcPr.find(qn("w:shd")).get(qn("w:fill")) if r.cells[0]._tc.tcPr.find(qn("w:shd")) is not None else None))
                for r in t.rows]

    assert fills(blue)[0] == ("14-Dec-26", "0070C0") and ("Real Return", "0070C0") in fills(blue) and ("Amount accepted", "0070C0") in fills(blue)
    assert fills(green)[0] == ("14-Dec-26", "006C5B") and ("New Borrowing/(Net Repayment)", "FFFF00") in fills(green)
    assert 'w:type="page"' in d.element.body.xml and [[c.text for c in r.cells] for r in blue.rows] == [[c.text for c in r.cells] for r in green.rows]
    red = green.rows[5].cells[0].paragraphs[0].runs[0].font.color.rgb
    assert str(red) == "FF0000" and str(green.rows[-1].cells[0].paragraphs[0].runs[0].font.color.rgb) == "000000"
    assert tn.filename(n) == "T-Bond results analysis 14.12.26.docx"


def test_the_parser_reads_the_extra_rows_of_a_real_switch_and_a_reopening():
    from cytonn_weekly.fixed_income import cbk_auctions as c
    from pathlib import Path
    src = Path(__file__).parent / "fixtures" / "sources"
    t, x = c._tables_and_text((src / "cbk_tbond_2026-07-15_switch.pdf").read_bytes())
    r = c.parse_tbond_results(t, x)
    row = r["rows"][0]
    assert (row["due_date"], row["competitive_kes_m"], row["noncompetitive_kes_m"], row["price"]) == ("1-Nov-2032", 7944.29, 10.43, 98.6714)
    assert r["source_securities"].startswith("T-BOND ISSUE NO. FXD1/2021/005") and tn.source_phrase(r["source_securities"]) == "FXD1/2021/005"
    assert tn.due_date("1-Nov-2032") == "1-Nov-32"


def test_the_job_routes_show_the_steps_and_serve_the_word_file(tmp_path):
    from notice_helpers import run_job
    from fastapi.testclient import TestClient
    from api.main import create_app
    fetchers = fiw.Fetchers(tbonds=lambda start, end: {"auctions": [DEC]}, cpi=lambda month: CPI_NOV,
                            tbond_history=lambda start, end, folder: HISTORY)
    client = TestClient(create_app(db_path=tmp_path / "app.db", inputs_root=tmp_path / "inputs", fi_fetchers=fetchers))
    job = run_job(client, "tbond", "2026-12-10")
    assert job["status"] == "done" and [n["value_date"] for n in job["result"]["notices"]] == ["2026-12-14"]
    assert [s["label"] for s in job["steps"]][0] == "Looking up CBK's T-bond results" and all(s["status"] != "running" for s in job["steps"])
    r = client.get(job["result"]["notices"][0]["docx_url"])
    assert r.status_code == 200 and "T-Bond results analysis 14.12.26.docx" in unquote(r.headers["content-disposition"])
    assert docx.Document(io.BytesIO(r.content)).paragraphs[0].text == "T-Bond Auction Results"
    assert client.get("/api/notice-files/tbond/2026-12-15.docx").status_code == 404
    assert client.get("/api/notice-files/nothing/2026-12-14.docx").status_code == 404
    assert client.post("/api/notices/tbond/jobs?day=not-a-date").status_code == 422
    assert client.get("/api/notices/jobs/unknown").status_code == 404


def test_when_knbs_cannot_be_read_the_page_says_why(tmp_path):
    def broken(month):
        raise LookupError(f"KNBS CPI release for {month:%B %Y} not found: certificate verify failed")

    fetchers = fiw.Fetchers(tbonds=lambda start, end: {"auctions": [DEC]}, cpi=broken, tbond_history=lambda start, end, folder: HISTORY)
    got = tn.build_notices(date(2026, 12, 11), tmp_path, fetchers)
    assert any("November 2026" in w and "certificate verify failed" in w for w in got["warnings"])
    assert len(got["notices"][0]["paragraphs"]) == 2 and got["notices"][0]["warnings"]
