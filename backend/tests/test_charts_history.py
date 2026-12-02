"""The two NASI charts drawn from the history store (charts/nasi_store.py), with invented figures."""

from datetime import timedelta

from cytonn_weekly.charts.block import HISTORY, HISTORY_LINE, chart_blocks, chart_counts, chart_parts
from cytonn_weekly.charts.nasi_store import read_nasi_store
from cytonn_weekly.charts.specs import NASI_PE, NASI_YIELD
from cytonn_weekly.history import store
from tests.chart_helpers import FRIDAY, book, day

MISSING = ("The equities workbook for this week is not among this week's inputs.", "Upload it and draft again.")
QUOTED = {"pe": "10.0x", "pe_average": "10.4x", "dividend_yield": "5.0%", "dividend_yield_average": "5.0%"}


def fill(path, weeks=60, newest=FRIDAY):
    """Confirmed weekly points of both series, newest on ``newest``: the P/E 10.0 rising a tenth a week back, the yield 5.0 flat."""
    items = []
    for key, unit, label in (("eq.pe", "multiple", "Market P/E"), ("eq.dividend_yield", "pct", "Market dividend yield")):
        for n in range(weeks):
            d = day(n, newest).isoformat()
            value = f"{10.0 + n * 0.1:.1f}" if key == "eq.pe" else "5.0"
            items.append({"key": key, "unit": unit, "section": "equities", "cadence": "week", "label": label, "as_of": d, "week_ending": d,
                          "value": value, "origin": "workbook_import", "source_kind": "workbook_cell", "source_ref": "invented",
                          "confirmed_by": store.IMPORT})
    store.record_many(path, items)


def test_with_no_workbook_the_charts_are_drawn_from_the_store(tmp_path):
    path = tmp_path / "h.db"
    fill(path)
    blocks, files = chart_blocks(None, "Equities workbook", FRIDAY, QUOTED, MISSING, db_path=path)
    assert [(b["chart_id"], b["status"], b["origin"]) for b in blocks] == [("nasi_pe", "drawn", HISTORY), ("nasi_yield", "drawn", HISTORY)]
    assert set(files) == {"nasi_pe", "nasi_yield"} and blocks[0]["source"]["line"] == HISTORY_LINE
    assert blocks[0]["last_value"]["display"] == "10.0x" and blocks[0]["stated"] is None
    assert [p.key for p in chart_parts(blocks[0])] == ["point", "average", "freshness", "defects", "source"]
    assert sum(chart_counts(blocks[0]).values()) == 5


def test_too_few_stored_points_or_a_stale_newest_one_leaves_the_chart_undrawn(tmp_path):
    short, old = tmp_path / "short.db", tmp_path / "old.db"
    fill(short, weeks=10)
    fill(old, newest=FRIDAY - timedelta(days=7))
    for path, kind in ((short, "too_few"), (old, "stale")):
        series = read_nasi_store(path, NASI_PE, FRIDAY)
        assert not series.drawn and kind in {d.kind for d in series.defects}
        blocks, files = chart_blocks(None, "Equities workbook", FRIDAY, QUOTED, MISSING, db_path=path)
        assert [b["status"] for b in blocks] == ["no_workbook", "no_workbook"] and files == {}
    assert not read_nasi_store(tmp_path / "empty.db", NASI_YIELD, FRIDAY).drawn


def test_an_earlier_report_never_reads_later_points(tmp_path):
    path = tmp_path / "h.db"
    fill(path, weeks=80)
    earlier = FRIDAY - timedelta(days=7 * 10)
    series = read_nasi_store(path, NASI_PE, earlier)
    assert series.drawn and series.latest.day == earlier and len(series.points) == 70


def test_a_workbook_that_cannot_give_the_chart_falls_back_to_the_store_and_a_good_one_still_wins(tmp_path):
    path = tmp_path / "h.db"
    fill(path)
    stale, _ = chart_blocks(book(newest=day(1)), "Equities workbook", FRIDAY, QUOTED, MISSING, db_path=path)
    assert [(b["status"], b.get("origin")) for b in stale] == [("drawn", HISTORY)] * 2
    good, _ = chart_blocks(book(), "Equities workbook", FRIDAY, QUOTED, MISSING, db_path=path)
    assert [(b["status"], b.get("origin")) for b in good] == [("drawn", None)] * 2


def test_a_workbook_that_cannot_give_the_chart_stays_flagged_when_the_store_cannot_either(tmp_path):
    blocks, _ = chart_blocks(book(newest=day(1)), "Equities workbook", FRIDAY, QUOTED, MISSING, db_path=tmp_path / "empty.db")
    assert [b["status"] for b in blocks] == ["not_drawn", "not_drawn"] and all("origin" not in b for b in blocks)
