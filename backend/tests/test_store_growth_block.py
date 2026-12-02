"""The 91-day yield growth chart as a block (charts/store_block.py with charts/draw_bars.py): drawn from the store, its bars on
the block and in the series file, its review items, and a missing month that stops it.  Invented points only."""

import json
from datetime import date

import pytest

from cytonn_weekly.charts import block as chart_block
from cytonn_weekly.charts import store_block as sb
from cytonn_weekly.charts import store_series as ss
from cytonn_weekly.fixed_income import weekly as fi
from tests.test_store_growth import fill, mondays

SPEC = ss.TBILL_GROWTH
FRIDAY = date(2026, 11, 27)


def build(path, week=FRIDAY):
    blocks, files = sb.store_chart_blocks(path, week, specs=(SPEC,))
    return blocks[0], files


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    path = tmp_path_factory.mktemp("growth") / "h.db"
    fill(path, value=lambda d: "8.5" if d.month % 2 else "8.4")
    return build(path)


def test_the_growth_chart_is_drawn_with_its_bars_on_the_block(full):
    b, files = full
    assert (b["status"], b["origin"], b["chart_id"]) == ("drawn", "store", "tbill_growth")
    assert len(b["bars"]) == 13 and b["bars"][0]["label"] == "Nov-25" and b["bars"][-1]["label"] == "Nov MTD"
    assert b["bars"][0]["display"] == "10.0" and b["bars"][1]["display"] == "(10.0)"     # Nov 8.5 on Oct 8.4, then back
    assert set(files) == {"tbill_growth"} and b["alt"].startswith(fi.CHARTS[0])


def test_its_caption_is_the_section_s_first_chart(full):
    assert full[0]["caption"] == fi.CHARTS[0] and full[0]["caption"] in fi.CHART_AFTER["tbills"]


def test_the_series_file_carries_the_points_and_the_bars(full):
    data = json.loads(full[1]["tbill_growth"]["json"])
    assert len(data["bars"]) == 13 and data["bars"][-1]["to_date"] is True
    assert data["lines"][0]["subject"] == "91-day"


def test_four_review_items_and_the_bars_say_how_they_are_worked_out(full):
    parts = chart_block.chart_parts(full[0])
    assert [p.key for p in parts] == ["freshness", "defects", "average", "source"]
    assert [p.status for p in parts] == ["clean", "clean", "not_auto_verified", "not_auto_verified"]
    assert "value date" in parts[2].note and "Nov MTD" in parts[2].ref
    assert chart_block.chart_counts(full[0]) == {"clean": 2, "flagged": 0, "not_auto_verified": 2}


def test_a_month_with_no_auction_stops_the_chart_and_holds_the_section_up(tmp_path):
    path = tmp_path / "h.db"
    fill(path, skip=set(mondays(date(2026, 3, 2), date(2026, 3, 30))))
    b, files = build(path)
    assert b["status"] == "not_drawn" and files == {} and b["bars"] == []
    assert any("Mar 2026" in f.message for f in chart_block.chart_flags(b))
    assert all(p.status == "flagged" for p in chart_block.chart_parts(b))
