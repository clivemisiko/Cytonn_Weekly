"""Table 2 of the CBK bulletin in the layouts older issues use (weekly/cbk_bulletin.py ``_table_2``): "Usable" and "Official" titles,
the import-cover label wrapped over three lines, the label on a line of its own, and a date printed twice.  Text lines only."""

from datetime import date

import pytest

from cytonn_weekly.weekly import cbk_bulletin as cb

DAYS = "12-Jun-25 19-Jun-25 26-Jun-25 3-Jul-25 10-Jul-25"


def read(lines):
    out = cb.Bulletin(issue_date=None)
    cb._table_2(lines, out)
    return out


def test_the_current_layout_is_unchanged_and_has_no_named_basis():
    out = read(["Table 2: Foreign Exchange Reserves (USD Million)", DAYS,
                "1. CBK Foreign Exchange Reserves (USD Million) 12,194 12,163 12,292 12,009 11,951",
                "2. CBK Foreign Exchange Reserves (Months of Import Cover)* 5.3 5.3 5.4 5.2 5.2", "Source: Central Bank of Kenya"])
    assert [(r["usd_mn"], r["months"]) for r in out.reserves][0] == (12194.0, 5.3) and len(out.reserves) == 5
    assert out.reserves_basis == "total"


def test_a_usable_title_and_a_wrapped_months_label_are_read_and_the_basis_is_kept():
    out = read(["Table 2: Usable Foreign Exchange Reserves (USD Million)", DAYS,
                "1. CBK Usable Foreign Exchange Reserves (USD Million)* 12,133 12,168 12,394 12,384 12,477",
                "2. CBK Usable Foreign Exchange Reserves (Months of Import", "5.3 5.3 5.3 5.3 5.4", "Cover)**", "Source: Central Bank of Kenya"])
    assert [r["months"] for r in out.reserves] == [5.3, 5.3, 5.3, 5.3, 5.4] and out.reserves[0]["usd_mn"] == 12133.0
    assert out.reserves[0]["date"] == date(2025, 6, 12) and out.reserves_basis == "usable"


def test_the_label_on_a_line_of_its_own_takes_the_figures_from_the_next_line():
    out = read(["Table 2: Foreign Exchange Reserves (USD Million)", DAYS,
                "1. CBK Foreign Exchange Reserves (USD Million) 12,194 12,163 12,292 12,009 11,951",
                "2. CBK Foreign Exchange Reserves (Months of Import Cover)*", "5.3 5.3 5.4 5.2 5.2"])
    assert [r["months"] for r in out.reserves] == [5.3, 5.3, 5.4, 5.2, 5.2]


def test_an_official_title_is_found_too():
    out = read(["Table 2: Official Foreign Exchange Reserves (USD Million)", DAYS,
                "1. CBK Usable Foreign Exchange Reserves (USD Million) 7,404 7,349 7,503 7,744 7,856",
                "2. CBK Usable Foreign Exchange Reserves (Months of Import Cover)* 3.8 3.8 3.9 4.0 4.1"])
    assert len(out.reserves) == 5 and out.reserves_basis == "official"


def test_a_date_printed_twice_with_the_same_figures_is_one_point_and_with_different_figures_is_refused():
    same = ["Table 2: Official Foreign Exchange Reserves (USD Million)", "29-Aug-24 29-Aug-24 05-Sep-24",
            "1. CBK Usable Foreign Exchange Reserves (USD Million) 7,404 7,404 7,503",
            "2. CBK Usable Foreign Exchange Reserves (Months of Import Cover)* 3.8 3.8 3.9"]
    assert [r["date"] for r in read(same).reserves] == [date(2024, 8, 29), date(2024, 9, 5)]
    different = same[:2] + ["1. CBK Usable Foreign Exchange Reserves (USD Million) 7,404 7,349 7,503", same[3]]
    with pytest.raises(cb.BulletinParseError, match="twice with different figures"):
        read(different)


@pytest.mark.parametrize("label", ["Public Holiday", "PUBLIC HOLIDAY (EID)", "Public Holiday (Good Friday)", "Holiday"])
def test_every_wording_of_a_closed_day_is_skipped_in_tables_1_and_3(label):
    t3 = ["Table 3: Money Market", "Date Number of Deals Value (KSh M) Average Interbank Rate (%)", f"7-Apr-23 {label}",
          "6-Apr-23 34 10,830.00 9.62", "Source: Central Bank of Kenya"]
    out = cb.Bulletin(issue_date=None)
    cb._table_3(t3, out)
    assert [r["date"] for r in out.interbank] == [date(2023, 4, 6)] and out.interbank_basis == "interbank"
    t1 = ["Table 1: Kenya Shilling Exchange Rates", "6-Apr-23 132.50 164.20", f"7-Apr-23 {label}", "Source: Central Bank of Kenya"]
    one = cb.Bulletin(issue_date=None)
    cb._table_1(t1, one)
    assert list(one.exchange_rates) == [date(2023, 4, 6)]


def test_the_basis_of_the_interbank_rate_is_the_columns_heading():
    out = cb.Bulletin(issue_date=None)
    cb._table_3(["Table 3: Money Market", "Date Number of Deals Value (KSh M) KESONIA (%)*", "14-Nov-25 30 22,550.00 9.22"], out)
    assert out.interbank_basis == "kesonia" and out.interbank[0]["kesonia"] == 9.22
