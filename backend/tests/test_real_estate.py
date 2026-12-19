"""Real Estate: the Ibuka PDF parser against a real weekly summary, the review run, the stubs."""

from datetime import date
from pathlib import Path

import pytest

from cytonn_weekly.common.http import NotFound
from cytonn_weekly.review.blocks import CLAIM
from cytonn_weekly.review.model import CLEAN, NOT_AUTO_VERIFIED, TABLE_ROW
from cytonn_weekly.real_estate import fetcher, stubs
from cytonn_weekly.real_estate.review_run import SECTION, SECTOR_BRIEFS, build_real_estate_review
from tests.section_helpers import TODAY, FakeNarrativeProvider, real_estate_review, reits

IBUKA_PDF = (Path(__file__).parent / "fixtures" / "sources" / "ibuka_2026-09-25.pdf").read_bytes()

# The REIT rows exactly as pdfplumber extracted them from the 25 Sept 2026 summary (digits kerned apart).
REAL_TABLE = [[
    ["ACORN D-REIT", "Real Estate", "2 9.65", "2 9.59", "2 9.65", "-", "-", "292,576,849", "8 ,674,903,573"],
    ["ACORN I-REIT", "Real Estate", "2 4.44", "2 3.75", "2 4.44", "-", "-", "405,022,492", "9 ,898,749,704"],
    ["ILAM FAHARI-I REIT", "Real Estate", "13.80", "11.00", "13.80", "-", "-", "180,972,300", "2 ,497,417,740"],
    ["BATIAN INCOME PROPERTY FUND", "Real Estate", "1 00.00", "100.00", "100.00", "-", "-", "29,933,476", "2 ,993,347,600"],
]]


def test_ibuka_url_follows_nse_naming():
    assert fetcher.ibuka_url(date(2026, 9, 25)).endswith("Unquoted-Securities-Platform-Ibuka-Weekly-Summary_25-09-2026.pdf")


def test_parse_tables_repairs_kerned_digits_and_ignores_other_funds():
    got = fetcher.parse_tables(REAL_TABLE)
    assert got == {
        "ACORN D-REIT": {"price": 29.65, "market_cap": 8674903573.0, "volume": 0.0},
        "ACORN I-REIT": {"price": 24.44, "market_cap": 9898749704.0, "volume": 0.0},
        "ILAM FAHARI-I REIT": {"price": 13.8, "market_cap": 2497417740.0, "volume": 0.0},
    }


def test_parse_pdf_reads_the_real_summary():
    parsed = fetcher.parse_pdf(IBUKA_PDF)
    assert parsed["as_of"] == "2026-09-25"
    assert parsed["reits"] == fetcher.parse_tables(REAL_TABLE)


def _getter(files):
    def get(url):
        if url in files:
            return files[url]
        raise NotFound(url)
    return get


def test_fetch_reits_walks_back_to_the_latest_summary_and_computes_changes():
    files = {fetcher.ibuka_url(date(2026, 9, 25)): IBUKA_PDF, fetcher.ibuka_url(date(2026, 9, 18)): IBUKA_PDF,
             fetcher.ibuka_url(date(2025, 12, 26)): IBUKA_PDF, fetcher.ibuka_url(date(2025, 9, 19)): IBUKA_PDF}
    out = fetcher.fetch_reits(TODAY, get=_getter(files))
    d = {r["reit"]: r for r in out["rows"]}
    assert out["as_of"] == "2026-09-25" and out["warnings"] == []
    assert d["ACORN_D"]["price"] == 29.65 and d["ACORN_D"]["inception_gain_pct"] == 48.25
    assert d["ACORN_D"]["wow_pct"] == 0.0 and d["ACORN_D"]["ytd_pct"] == 0.0  
    assert out["year_ago_as_of"] == "2025-09-19" and d["ACORN_D"]["year_ago_price"] == 29.65 and d["ACORN_D"]["volume"] == 0.0
    assert d["FAHARI"]["market_cap_kes_bn"] == pytest.approx(2.49741774)


def test_fetch_reits_leaves_changes_empty_rather_than_guessing():
    out = fetcher.fetch_reits(TODAY, get=_getter({fetcher.ibuka_url(date(2026, 9, 25)): IBUKA_PDF}))
    assert all(r["wow_pct"] is None and r["ytd_pct"] is None and r["year_ago_price"] is None for r in out["rows"])
    assert len(out["warnings"]) == 3


def test_fetch_reits_with_no_summary_at_all_is_marked_missing():
    out = fetcher.fetch_reits(TODAY, get=_getter({}))
    assert out["missing"] and all(r["price"] is None for r in out["rows"])
    assert "no Ibuka weekly summary" in out["warnings"][0]


def _reits_block(review):
    return next(b for b in review.section["blocks"] if b["id"] == "reits")


def test_review_closes_with_reits_and_checks_clean():
    review = real_estate_review()
    blocks = review.section["blocks"]
    assert review.section["section"] == SECTION
    assert [b["id"] for b in blocks] == ["sector_industry", "industry_closing", "sector_residential", "sector_land",
                                         "sector_hospitality", "reits_prices", "chart_reits_performance", "reits",
                                         "standing", "outlook_reits"]
    assert _reits_block(review)["numeral"] == "VIII" and _reits_block(review)["export"] is False
    assert _reits_block(review)["rows"][1] == {"reit": "ACORN_I", "name": "Acorn I-REIT", "price": "24.4", "inception_gain_pct": "22.2%"}
    rows = [i for i in review.review_items if i.kind == TABLE_ROW]
    assert len(rows) == 3 and all(i.status == CLEAN for i in rows)
    assert all(i.status == NOT_AUTO_VERIFIED for i in review.review_items if i.kind == CLAIM)


def test_reit_prices_print_as_cytonn_weekly_38_2026_did():
    """Same Ibuka prices, same strings as the real report: "traded at Kshs 29.7 and Kshs 24.4 per unit",
    "ILAM Fahari I-REIT traded at Kshs 13.8".  29.65 -> 29.7 also pins round-half-up."""
    prices = [r["price"] for r in _reits_block(real_estate_review())["rows"]]
    assert prices == ["29.7", "24.4", "13.8"]


def test_reit_gains_are_from_the_unrounded_price_as_cytonn_weekly_45_2026_printed_them():
    """#45.2026 printed "a 48.3% and 22.2% gain for the D-REIT and I-REIT, respectively, from the Kshs 20.0 inception
    price" beside prices of Kshs 29.7 and 24.4, and Fahari's "31.0% loss", so the gain is taken from Ibuka's 2 dp price
    (29.65 / 24.44 / 13.80), not from the 1 dp price shown (which would give #38.2026's 48.5% and 22.0%), and rounded half
    up once at the end: 48.25 prints as 48.3.  Not w/w, not YTD."""
    files = {fetcher.ibuka_url(date(2026, 9, 18)): IBUKA_PDF}  # same REIT prices as the 18 Sept summary (checked)
    out = fetcher.fetch_reits(date(2026, 9, 18), get=_getter(files))
    assert [r["price"] for r in out["rows"]] == [29.65, 24.44, 13.8]
    assert [r["inception_gain_pct"] for r in out["rows"]] == [48.25, 22.2, -31.0]
    assert [c["key"] for c in fetcher.COLUMNS] == ["name", "price", "inception_gain_pct"]
    shown = [r["inception_gain_pct"] for r in _reits_block(real_estate_review())["rows"]]
    assert shown == ["48.3%", "22.2%", "(31.0%)"]
    assert fetcher.inception_gain_pct(None) is None


def test_each_sector_is_drafted_from_its_own_snips_and_a_quiet_one_is_not_included():
    provider = FakeNarrativeProvider(no_story={"hospitality"})
    review = real_estate_review(provider)
    assert provider.calls == [b.id for b in SECTOR_BRIEFS if b.id not in ("mixed_use", "infrastructure")]   # the helper confirms no snip for these
    hospitality = next(b for b in review.section["blocks"] if b["id"] == "sector_hospitality")
    assert hospitality["kind"] == "unavailable" and hospitality["sector"] == "hospitality"


def test_source_warnings_reach_the_section():
    review = build_real_estate_review(provider=FakeNarrativeProvider(), today=TODAY,
                                      fetch_reits=lambda _t: reits(warnings=["YTD change left empty"]))
    assert "YTD change left empty" in review.section["warnings"]


def test_structured_stubs_fail_loudly():
    with pytest.raises(NotImplementedError, match="CBK mortgage"):
        stubs.fetch_cbk_mortgage_stats(2025)
    with pytest.raises(NotImplementedError, match="price index"):
        stubs.fetch_residential_price_index("2025Q4")


OLD_LAYOUT_TABLE = [[
    ["Closing Total Total Issued Market\nSecurity Highest Price (KES) Lowest Price (KES) Unit Price (KES) Weekly Volume (KES) "
     "Weekly Turnover (KES) Units Capitalisation (KES)", None, None, None, None, None, None, None],
    ["ACORN D-REIT", "2 7.36", "2 6.68", "2 7.36", "-", "-", "275,869,935", "7 ,547,801,422"],
    ["ACORN I-REIT", "2 3.24", "2 2.91", "2 3.24", "-", "-", "350,377,644", "8 ,142,776,447"],
    ["ILAM FAHARI-I REIT", "1 1.00", "11.00", "11.00", "-", "-", "180,972,300", "1 ,990,695,300"],
]]


def test_parse_tables_reads_the_2025_layout_that_has_no_segment_column():
    got = fetcher.parse_tables(OLD_LAYOUT_TABLE)
    assert {k: v["price"] for k, v in got.items()} == {"ACORN D-REIT": 27.36, "ACORN I-REIT": 23.24, "ILAM FAHARI-I REIT": 11.0}
    assert got["ACORN D-REIT"]["market_cap"] == 7547801422


def test_the_year_start_summary_is_found_among_earlier_fridays_and_dated(monkeypatch):
    prices = {"2026-09-25": 29.65, "2025-12-05": 27.36}

    def parse(body):
        day = body.decode()
        return {"as_of": day, "reits": {n: {"price": prices[day], "market_cap": 1e9} for _, _, n in fetcher.REITS}}

    monkeypatch.setattr(fetcher, "parse_pdf", parse)
    files = {fetcher.ibuka_url(date(2026, 9, 25)): b"2026-09-25", fetcher.ibuka_url(date(2025, 12, 5)): b"2025-12-05"}
    out = fetcher.fetch_reits(date(2026, 9, 25), get=_getter(files))
    assert out["ytd_base_as_of"] == "2025-12-05" and out["rows"][0]["ytd_base_price"] == 27.36
    assert any("2025-12-05" in w and "not the year end" in w for w in out["warnings"])


def test_a_weeks_volume_is_read_as_units_a_dash_as_none_traded_and_a_blank_as_not_known():
    row = ["ACORN D-REIT", "Real Estate", "2 9.65", "2 9.59", "2 9.65", "4 9,228.00", "1,459,610", "292,576,849", "8 ,674,903,573"]
    got = lambda cell: fetcher.parse_tables([[row[:5] + [cell] + row[6:]]])["ACORN D-REIT"]["volume"]   # noqa: E731
    assert (got("4 9,228.00"), got("-"), got(""), got(None)) == (49228.0, 0.0, None, None)


def test_a_year_before_a_leap_day_is_the_28th():
    assert fetcher.year_before(date(2028, 2, 29)) == date(2027, 2, 28) and fetcher.year_before(date(2026, 11, 27)) == date(2025, 11, 27)


def test_missing_ibuka_summary_does_not_stop_the_draft():
    """NSE sometimes publishes no weekly summary; the REIT rows come back empty with a warning instead of a LookupError."""
    from datetime import date
    from cytonn_weekly.common.http import NotFound
    from cytonn_weekly.real_estate import fetcher

    def nothing(url):
        raise NotFound(url)

    out = fetcher.fetch_reits(date(2026, 12, 18), get=nothing)
    assert out["missing"] and out["source_url"] is None and out["as_of"] is None
    assert [r["price"] for r in out["rows"]] == [None, None, None]
    assert all("no Ibuka weekly summary" in r["error"] for r in out["rows"])
    assert "2026-12-18" in out["warnings"][0]
