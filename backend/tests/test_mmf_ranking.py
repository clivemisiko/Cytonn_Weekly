"""The MMF ranking PDF (fixed_income/mmf_ranking.py): ranks, printed figures, the Cytonn row, refusals and the one-page file."""

from datetime import date
from decimal import Decimal

import pytest

from cytonn_weekly.fixed_income import mmf_ranking as mr

DAY = date(2026, 12, 3)
KES = [
    {"fund": "Orient Kasha Money Market Fund", "rate": "11.08"},
    {"fund": "Cytonn Money Market Fund ( Dial *809# or download Cytonn App)", "rate": "11.09"},
    {"fund": "Faulu Money Market Fund", "rate": 10.97},
]
USD = [{"fund": "Rejesha Money Market Fund", "rate": "7.43"}, {"fund": "Etica Money Market Fund USD", "rate": "6.37"}]


def test_rank_orders_highest_first_and_prints_two_decimals():
    rows = mr.rank(mr.to_funds(KES, "KES"))
    assert [(r[0], r[2]) for r in rows] == [("1", "11.09%"), ("2", "11.08%"), ("3", "10.97%")]
    assert rows[0][1].startswith("Cytonn")


def test_equal_printed_rates_share_a_rank_and_order_by_name():
    funds = mr.to_funds([{"fund": "B Fund", "rate": "9.004"}, {"fund": "A Fund", "rate": "8.996"}, {"fund": "C Fund", "rate": "8.5"}], "KES")
    assert [(r[0], r[1], r[2]) for r in mr.rank(funds)] == [("1", "A Fund", "9.00%"), ("1", "B Fund", "9.00%"), ("3", "C Fund", "8.50%")]


def test_rates_round_half_up_not_to_even():
    assert mr.rank(mr.to_funds([{"fund": "X", "rate": "10.125"}], "KES"))[0][2] == "10.13%"


def test_percent_sign_and_float_input_are_accepted():
    assert [f.rate for f in mr.to_funds([{"fund": "X", "rate": "10.5%"}, {"fund": "Y", "rate": 9.1}], "KES")] == [Decimal("10.5"), Decimal("9.1")]


@pytest.mark.parametrize("row,why", [
    ({"fund": "", "rate": "9"}, "no fund name"),
    ({"fund": "X", "rate": "abc"}, "not a number"),
    ({"fund": "X", "rate": None}, "not a number"),
    ({"fund": "X", "rate": "0"}, "outside"),
    ({"fund": "X", "rate": "55"}, "outside"),
    ({"fund": "X", "rate": "NaN"}, "outside"),
])
def test_bad_rows_are_refused_in_words(row, why):
    with pytest.raises(mr.RankingError, match=why):
        mr.to_funds([row], "Shilling funds")


def test_a_fund_twice_is_refused():
    with pytest.raises(mr.RankingError, match="more than once"):
        mr.to_funds([{"fund": "X Fund", "rate": "9"}, {"fund": "x fund", "rate": "8"}], "KES")


def test_cytonn_row_is_found_by_its_name_prefix():
    assert mr.is_cytonn("Cytonn Money Market Fund USD ( Dial *809# or download Cytonn App)")
    assert not mr.is_cytonn("Old Mutual Money Market Fund")


def test_pdf_is_one_letter_page_with_both_titles_and_every_fund():
    pdfplumber = pytest.importorskip("pdfplumber")
    import io
    data = mr.render_pdf(KES, USD, DAY)
    assert data.startswith(b"%PDF")
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        assert len(pdf.pages) == 1
        assert (pdf.pages[0].width, pdf.pages[0].height) == (612, 792)
        text = pdf.pages[0].extract_text()
    assert "Money Market Fund Yield for Fund Managers as published on 03/12/2026" in text
    assert "USD Money Market Fund Yield for Fund Managers as published on 03/12/2026" in text
    for needle in ("Rank", "Effective Annual Rate", "11.09%", "Orient Kasha Money Market Fund", "7.43%", "Etica Money Market Fund USD"):
        assert needle in text


def test_pdf_without_usd_has_one_table():
    pdfplumber = pytest.importorskip("pdfplumber")
    import io
    with pdfplumber.open(io.BytesIO(mr.render_pdf(KES, None, DAY))) as pdf:
        assert "USD Money Market" not in pdf.pages[0].extract_text()


def test_the_full_sample_size_fits_one_page():
    kes = [{"fund": f"Fund {i} Money Market Fund", "rate": str(12 - i * 0.1)} for i in range(34)]
    usd = [{"fund": f"Fund {i} USD", "rate": str(8 - i * 0.2)} for i in range(14)]
    assert mr.render_pdf(kes, usd, DAY).startswith(b"%PDF")


def test_too_many_rows_and_missing_inputs_are_refused():
    many = [{"fund": f"F{i}", "rate": "9"} for i in range(80)]
    with pytest.raises(mr.RankingError, match="one page"):
        mr.render_pdf(many, None, DAY)
    with pytest.raises(mr.RankingError, match="date"):
        mr.render_pdf(KES, None, None)
    with pytest.raises(mr.RankingError, match="no shilling"):
        mr.render_pdf([], None, DAY)
