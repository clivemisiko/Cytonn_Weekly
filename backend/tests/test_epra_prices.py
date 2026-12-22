import copy
import json
from datetime import date
from pathlib import Path

import pytest

from cytonn_weekly.fixed_income import epra_prices as ep
from cytonn_weekly.fixed_income import weekly as fiw
from cytonn_weekly.weekly.week import Week
from tests import weekly_helpers as wh
from tests.test_weekly_fixed_income import NOVEMBER, _Form, blocks, fetchers, figures, inputs

# The words the OCR engine read on the needed pages of EPRA's November and December 2026 releases (scans with no text layer).
WORDS = json.loads((Path(__file__).parent / "fixtures" / "sources" / "epra_pump_price_ocr_words_2026-11_2026-12.json")
                   .read_text(encoding="utf-8"))
DEC, NOV = date(2026, 12, 15), date(2026, 11, 15)
DECEMBER = Week(date(2026, 12, 18))


def parse(month, start, change=None):
    release = copy.deepcopy(WORDS[month])
    if change:
        page, old, new = change
        hit = [w for w in release["words"][page] if w[4] == old]
        assert hit, f"{old} is not on page {page}"
        for w in hit:
            w[4] = new
    return ep.parse_release(lambda n: [tuple(w) for w in release["words"].get(str(n), [])], release["pages"], start)


def site(seen=None):
    """EPRA's two pages and their PDFs, and a reader that returns the captured words' figures."""
    pdfs = {DEC: b"dec", NOV: b"nov"}
    menu = '<a href="/sites/default/files/2025-06/EPRA%20National%20Values%20%26%20Principles%20of%20Governance.pdf">'

    def get(url):
        for start, data in pdfs.items():
            if url == ep.page_url(start):
                return f'{menu}<a href="/sites/default/files/{start:%Y-%m}/FINAL%20EPRA%20PRESS%20RELEASE-%20SIGNED.pdf">'.encode()
            if url.endswith(f"/{start:%Y-%m}/FINAL%20EPRA%20PRESS%20RELEASE-%20SIGNED.pdf"):
                return data
        raise LookupError(f"404 {url}")

    def read(data, start):
        if seen is not None:
            seen.append(start)
        return parse({b"dec": "12", b"nov": "11"}[data], start)

    return {"get": get, "read": read}


def test_a_release_gives_each_nairobi_price_twice_and_the_landed_costs():
    assert parse("12", DEC) == {
        "prices": {"super_petrol": [223.96, 223.96], "diesel": [224.76, 224.76], "kerosene": [195.24, 195.24]},
        "landed": {"super_petrol": [1037.3, 975.53], "diesel": [1137.09, 1076.81], "kerosene": [1106.11, 928.43]}}
    assert parse("11", NOV)["prices"]["kerosene"] == [219.87, 219.87]


def test_another_cycles_release_or_an_unread_table_is_refused():
    with pytest.raises(ValueError, match="cycle from 15 November 2026"):
        parse("12", NOV)
    with pytest.raises(ValueError, match="breakdown of Nairobi"):
        parse("12", DEC, ("10", "195.24", "19S.24"))


def test_a_misread_landed_cost_leaves_the_table_out():
    assert parse("12", DEC, ("0", "975.53", "915.53"))["landed"] is None


def test_the_cycle_and_its_page_follow_from_the_date():
    assert ep.page_url(DEC) == ("https://www.epra.go.ke/maximum-retail-petroleum-prices-kenya-period-15th-december-2026-"
                                "14th-january-2027")
    assert ep.previous_cycle(date(2027, 1, 15)) == DEC and ep.previous_cycle(DEC) == NOV
    for friday, cycle in ((date(2026, 12, 18), (DEC, True)), (date(2026, 12, 25), (DEC, False)), (date(2026, 11, 13), (NOV, True)),
                          (date(2026, 11, 20), (NOV, False)), (date(2027, 1, 8), (DEC, False))):
        assert fiw.fuel_cycle(Week(friday)) == cycle


def test_the_pdf_is_found_on_the_page_and_read_once(tmp_path):
    seen = []
    for _ in range(2):
        got = ep.fetch_prices(DEC, tmp_path, **site(seen))
    assert got["pdf_url"].endswith("/2026-12/FINAL%20EPRA%20PRESS%20RELEASE-%20SIGNED.pdf")
    assert got["previous"]["prices"]["diesel"] == [227.76, 227.76] and seen == [DEC, NOV]
    with pytest.raises(LookupError, match="0 press release PDFs"):
        ep.fetch_release(DEC, None, get=lambda url: b"<html></html>")


def test_the_fuel_paragraph_as_the_issues_word_it():
    problems = []
    block = fiw.fuel_block(ep.fetch_prices(DEC, None, **site()), problems)
    assert block["title"] == "Fuel Prices effective 15th December 2026 to 14th January 2027" and problems == []
    first, second = block["body_md"].split("\n\n")
    assert first.endswith(
        "Notably, the maximum allowed prices in Nairobi for Kerosene, Super Petrol and Diesel decreased by Kshs 24.6, Kshs 3.0 and "
        "Kshs 3.0 per litre to Kshs 195.2, Kshs 224.0 and Kshs 224.8, respectively, from Kshs 219.9, Kshs 227.0 and Kshs 227.8, "
        "respectively, in November 2026.")
    assert second == (
        "In November 2026, the average landed costs per cubic metre for Kerosene, Super Petrol and Diesel decreased by 16.1%, 6.0% "
        "and 5.3% to USD 928.4, USD 975.5 and USD 1,076.8, respectively, from USD 1,106.1, USD 1,037.3 and USD 1,137.1, "
        "respectively, in October 2026.")
    assert figures(block)["fuel_kerosene"] == "195.2"


def test_prices_that_did_not_move_and_ones_that_moved_apart():
    got = ep.fetch_prices(DEC, None, **site())
    same = {**got, "previous": {**got["previous"], "prices": got["prices"]}, "landed": None}
    problems = []
    assert fiw.fuel_block(same, problems)["body_md"].endswith(
        "the maximum allowed prices in Nairobi for Super Petrol, Diesel and Kerosene remained unchanged at Kshs 224.0, Kshs 224.8 and "
        "Kshs 195.2 per litre, respectively.")
    assert "landed costs" in problems[0]
    apart = {**same, "previous": {**got["previous"], "prices": {**got["prices"], "diesel": [229.76, 229.76]}}}
    assert fiw.fuel_block(apart, [])["body_md"].endswith(
        "the maximum allowed prices in Nairobi for Diesel decreased by Kshs 5.0 per litre to Kshs 224.8 from Kshs 229.8 in November "
        "2026, while those for Super Petrol and Kerosene remained unchanged at Kshs 224.0 and Kshs 195.2 per litre, respectively.")


def test_without_the_previous_release_the_prices_stand_alone():
    got, problems = {**ep.fetch_prices(DEC, None, **site()), "previous": None, "previous_problem": "404"}, []
    assert "in Nairobi for Super Petrol, Diesel and Kerosene are Kshs 224.0, Kshs 224.8 and Kshs 195.2 per litre" in (
        fiw.fuel_block(got, problems)["body_md"])
    assert "could not be read (404)" in problems[0]


def test_the_drivers_part_reads_epra_itself_and_a_typed_price_wins():
    fetched = ep.fetch_prices(NOV, None, **site())
    assert fetched["previous"] is None   # October is not on the fake site
    read = fiw.inflation_drivers_block(None, _Form(), NOVEMBER, fetched)
    assert "put super petrol at Kshs 226.96, diesel at Kshs 227.76 and kerosene at Kshs 219.87 per litre" in read["body_md"]
    typed = fiw.inflation_drivers_block(None, _Form(fuel_cycle_start=NOV, fuel_diesel=230.0), NOVEMBER, fetched)
    assert typed["body_md"].endswith("put diesel at Kshs 230.00 per litre.")


def draft_december(tmp_path, fuel):
    seen = {}

    def draft(briefs, target, **kwargs):
        seen.update(briefs=briefs, earlier=kwargs["earlier"])
        return wh.no_draft(briefs, target, **kwargs)

    review = fiw.build_fixed_income_review(DECEMBER.ending, inputs=inputs.WeeklyInputs(DECEMBER, tmp_path),
                                           fetchers=fetchers(fuel=fuel), draft=draft)
    return review, seen


def test_the_draft_writes_the_prices_and_no_highlight_repeats_them(tmp_path):
    review, seen = draft_december(tmp_path, lambda start, folder: ep.fetch_prices(start, folder, **site()))
    block = blocks(review)["fuel_prices"]
    assert block["kind"] == "computed"
    assert not [i for i in review.review_items if "fuel_prices" in i.ref]   # both readings agree, so nothing is flagged
    assert block["title"] in seen["earlier"]["headings"] and not any("EPRA" in b.focus for b in seen["briefs"])


def test_epra_being_down_never_stops_the_draft(tmp_path):
    def down(start, folder):
        raise ConnectionError("no route")

    review, seen = draft_december(tmp_path, down)
    assert "fuel_prices" not in blocks(review) and any("EPRA" in b.focus for b in seen["briefs"])
    assert any("EPRA maximum retail pump prices: ConnectionError" in w for w in review.section["warnings"])
