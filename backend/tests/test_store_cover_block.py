"""The import cover chart as a block (charts/store_series.py reader, charts/store_block.py, charts/draw_dual.py): its two lines read
from the store, the freshness rule for Thursdays, the ceiling, the printed forms and its review items.  Invented points only."""

import json
from datetime import date, timedelta

import pytest

from cytonn_weekly.charts import block as chart_block
from cytonn_weekly.charts import store_block as sb
from cytonn_weekly.charts import store_series as ss
from cytonn_weekly.fixed_income import weekly as fi
from cytonn_weekly.history import store

SPEC = ss.IMPORT_COVER
FRIDAY = date(2026, 11, 27)


def put(path, key, unit, day, value):
    store.record(path, key=key, unit=unit, section="fixed_income", cadence="week", label="reserves", as_of=day.isoformat(),
                 week_ending=(day + timedelta(days=1)).isoformat(), value=str(value), origin="fetched", source_kind="source",
                 source_ref=f"https://x/{day}.pdf", confirmed_by=store.FETCHED)


def fill(path, first=date(2024, 11, 7), last=date(2026, 11, 26), skip=()):
    day, n = first, 0
    while day <= last:
        if day not in skip:
            put(path, "fi.reserves.months", "multiple", day, f"5.{n % 5}")
            put(path, "fi.reserves.usd_mn", "usd_mn", day, 14000 + n)
        day, n = day + timedelta(days=7), n + 1


def build(path, week=FRIDAY):
    blocks, files = sb.store_chart_blocks(path, week, specs=(SPEC,))
    return blocks[0], files


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    path = tmp_path_factory.mktemp("cover") / "h.db"
    fill(path)
    return build(path)


def test_the_window_and_the_two_lines_in_drawing_order(tmp_path):
    fill(tmp_path / "h.db")
    series = ss.read_store_series(tmp_path / "h.db", SPEC, FRIDAY)
    assert series.drawn and series.defects == ()
    assert [l.subject for l in series.lines] == ["Months of import cover", "Forex reserves"]
    assert series.lines[0].points[0].day == date(2024, 11, 7) and series.lines[0].latest.day == date(2026, 11, 26)


def test_the_thursday_of_the_report_week_is_fresh_and_the_week_before_is_stale(tmp_path):
    fill(tmp_path / "a.db", last=date(2026, 11, 19))
    stale = ss.read_store_series(tmp_path / "a.db", SPEC, FRIDAY)
    assert not stale.drawn and {d.kind for d in stale.defects if d.blocking} == {"stale"}
    fill(tmp_path / "b.db", last=date(2026, 11, 19))
    put(tmp_path / "b.db", "fi.reserves.months", "multiple", date(2026, 11, 25), "5.9")      # a holiday Thursday: the Wednesday's
    put(tmp_path / "b.db", "fi.reserves.usd_mn", "usd_mn", date(2026, 11, 25), 14605)        # figures are this week's
    assert ss.read_store_series(tmp_path / "b.db", SPEC, FRIDAY).drawn


def test_a_later_thursday_is_not_read_so_a_replay_is_the_chart_it_was_then(tmp_path):
    fill(tmp_path / "h.db")
    series = ss.read_store_series(tmp_path / "h.db", SPEC, date(2026, 11, 13))
    assert series.lines[0].latest.day == date(2026, 11, 12)


def test_the_cover_chart_is_drawn_and_its_points_print_in_the_bulletins_own_form(full):
    b, files = full
    assert (b["status"], b["origin"], b["chart_id"]) == ("drawn", "store", "import_cover")
    assert set(files) == {"import_cover"} and b["alt"].startswith(fi.CHARTS[5])
    latest = {l["subject"]: l["latest"]["display"] for l in b["lines"]}
    assert latest["Months of import cover"].count(".") == 1 and "," in latest["Forex reserves"]
    data = json.loads(files["import_cover"]["json"])
    assert [l["subject"] for l in data["lines"]] == ["Months of import cover", "Forex reserves"] and data["bars"] == []


def test_the_caption_is_the_section_s_import_cover_chart(full):
    assert full[0]["caption"] == fi.CHARTS[5] and full[0]["caption"] in fi.CHART_AFTER["shilling_support"]


def test_the_source_is_the_bulletin_not_the_t_bill_results(full):
    b, _ = full
    assert b["source"]["name"] == "CBK weekly bulletin, Table 2 (history store)"
    assert b["source"]["line"] == "From CBK weekly bulletin, Table 2 kept in the history store, not verified."
    parts = chart_block.chart_parts(b)
    assert [p.key for p in parts] == ["freshness", "defects", "source"]
    assert "Table 2 of its weekly bulletin" in parts[2].note and "auction" not in parts[2].note
    assert chart_block.chart_counts(b) == {"clean": 2, "flagged": 0, "not_auto_verified": 1}


def test_without_reserves_in_the_store_the_chart_is_not_drawn_and_the_section_is_held_up(tmp_path):
    b, files = build(tmp_path / "h.db")
    assert b["status"] == "not_drawn" and files == {}
    assert sum("holds no confirmed points" in d["message"] for d in b["defects"]) == 2
