"""Real Estate's REITs bar chart (charts/reit_chart.py), from the Ibuka figures the section already works out."""

from datetime import date, timedelta

from cytonn_weekly.charts.block import chart_counts, chart_parts
from cytonn_weekly.charts.reit_chart import CAPTION, CHART_ID, SOURCE_LINE, bars_of, reit_chart_block
from cytonn_weekly.real_estate.review_run import compose
from tests.section_helpers import FakeNarrativeProvider, reits

FRIDAY = date(2026, 9, 25)
DRAFT = {"pieces": [], "skipped": {}, "week_start": "2026-09-19", "week_end": "2026-09-25", "warnings": []}
STANDING = {"kind": "carried", "id": "standing", "title": "Standing text", "body_md": "Invented.", "role": "standing"}


def test_the_bars_are_each_reits_two_figures_rounded_half_up_once():
    bars, why = bars_of(reits())
    assert why == []
    assert [(b.name, str(b.inception), str(b.ytd)) for b in bars] == [
        ("Acorn D-REIT", "48.3", "18.6"), ("Acorn I-REIT", "22.2", "11.1"), ("ILAM Fahari I-REIT", "-31.0", "25.5")]


def test_a_drawn_block_holds_the_picture_hash_the_published_source_line_and_two_review_items():
    block, files = reit_chart_block(reits(), FRIDAY)
    assert block["status"] == "drawn" and block["origin"] == "reits" and block["chart_id"] == CHART_ID and block["caption"] == CAPTION
    assert block["source"]["line"] == SOURCE_LINE and block["newest_date"] == "2026-09-25"
    assert [(b["reit"], b["inception_gain"], b["ytd"]) for b in block["reit_bars"]][2] == ("ILAM Fahari I-REIT", "(31.0%)", "25.5%")
    assert files[CHART_ID]["png"][:8] == b"\x89PNG\r\n\x1a\n" and block["png_sha256"] and block["series_sha256"]
    assert [p.key for p in chart_parts(block)] == ["freshness", "source"] and sum(chart_counts(block).values()) == 2


def test_a_reit_with_no_price_or_no_year_start_price_stops_the_chart_and_nothing_is_estimated():
    data = reits()
    data["rows"][1] = {**data["rows"][1], "ytd_pct": None}
    data["rows"][2] = {**data["rows"][2], "price": None, "inception_gain_pct": None, "error": "not found"}
    block, files = reit_chart_block(data, FRIDAY)
    assert block["status"] == "not_drawn" and files == {} and block["png_sha256"] is None
    message = block["defects"][0]["message"]
    assert "Acorn I-REIT has no year-start price" in message and "ILAM Fahari I-REIT has no unit price" in message
    assert block["checks"]["defects"] and [p.key for p in chart_parts(block)] == ["defects"]


def test_a_summary_older_than_the_friday_is_flagged_and_the_chart_is_still_drawn():
    block, _ = reit_chart_block(reits(), FRIDAY + timedelta(days=7))
    assert block["status"] == "drawn" and [f["kind"] for f in block["checks"]["freshness"]] == ["stale"]


def test_compose_places_the_chart_after_the_reits_paragraph_only_when_asked_to():
    files = {}
    content = compose(DRAFT, reits(), STANDING, None, FRIDAY, files)
    ids = [b["id"] for b in content["blocks"]]
    assert ids.index(f"chart_{CHART_ID}") == ids.index("reits_prices") + 1
    assert content["chart_after"] == {"reits_prices": [CAPTION]} and content["chart_notes"] == [CAPTION] and CHART_ID in files
    plain = compose(DRAFT, reits(), STANDING)
    assert "chart_after" not in plain and all(b["kind"] != "chart" for b in plain["blocks"])


def test_a_year_start_summary_that_is_not_the_year_end_draws_the_chart_with_a_flag():
    block, _ = reit_chart_block({**reits(), "ytd_base_as_of": "2025-12-05"}, FRIDAY)
    flags = [f["message"] for f in block["checks"]["freshness"]]
    assert block["status"] == "drawn" and len(flags) == 1 and "2025-12-05" in flags[0] and "year-open prices" in flags[0]
    exact, _ = reit_chart_block({**reits(), "ytd_base_as_of": "2025-12-31"}, FRIDAY)
    assert exact["checks"]["freshness"] == []
