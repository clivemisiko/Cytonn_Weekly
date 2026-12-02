"""The T-bill chart block drawn from the history store (charts/store_block.py): its block, review items and files.
Invented points only."""

from datetime import date, timedelta
from io import BytesIO
from types import SimpleNamespace

import pytest
from docx import Document

from cytonn_weekly.charts import block as chart_block
from cytonn_weekly.charts import store as chart_files
from cytonn_weekly.charts import store_block as sb
from cytonn_weekly.charts import store_series as ss
from cytonn_weekly.fixed_income import weekly as fi
from cytonn_weekly.history import store
from cytonn_weekly.weekly import export

SPEC = ss.TBILL_YIELDS
FRIDAY = date(2026, 11, 27)


def put(path, subject, day, value="8.5"):
    store.record(path, key=SPEC.key, subject=subject, unit="pct", section="fixed_income", cadence="week", label="T-bill yield",
                 as_of=day.isoformat(), week_ending=(day - timedelta(days=3)).isoformat(), value=value, origin="fetched",
                 source_kind="source", source_ref=f"https://x/{day}.pdf", confirmed_by=store.FETCHED)


def fill(path, first=date(2025, 6, 2), last=date(2026, 11, 30), skip=()):
    day = first
    while day <= last:
        if day not in skip:
            for i, s in enumerate(SPEC.subjects):
                put(path, s, day, value=str(8 + i + (day - first).days % 5 / 10))
        day += timedelta(days=7)


def build(path, week=FRIDAY):
    blocks, files = sb.store_chart_blocks(path, week, specs=(SPEC,))
    assert len(blocks) == 1
    return blocks[0], files


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    path = tmp_path_factory.mktemp("full") / "history.db"
    fill(path)
    return build(path)


def test_a_full_store_draws_the_chart_and_its_files(full):
    b, files = full
    assert (b["status"], b["origin"], b["chart_id"], b["kind"]) == ("drawn", "store", "tbill_yields", "chart")
    assert set(files) == {"tbill_yields"} and set(files["tbill_yields"]) == {"png", "json"}
    assert b["png_sha256"] == chart_files.sha256(files["tbill_yields"]["png"])
    assert b["series_sha256"] == chart_files.sha256(files["tbill_yields"]["json"])
    assert b["alt"].startswith(b["caption"])


def test_the_caption_is_the_one_the_section_lists_so_the_export_can_place_it(full):
    assert full[0]["caption"] in fi.CHARTS and full[0]["caption"] in fi.CHART_AFTER["tbills"]


def test_the_block_names_its_source_and_has_no_workbook_figures(full):
    b, _ = full
    assert b["source"]["name"] == "CBK T-bill results (history store)" and b["source"]["line"] == sb.SOURCE_LINE
    assert (b["average"], b["stated"], b["last_value"]) == (None, None, None)
    assert [l["subject"] for l in b["lines"]] == ["91-day", "182-day", "364-day"]
    assert b["newest_date"] == "2026-11-30" and b["window"]["first"] == "2025-06-02"


def test_a_drawn_chart_has_three_items_two_clean_and_the_source_unverified(full):
    b, _ = full
    parts = chart_block.chart_parts(b)
    assert [p.key for p in parts] == ["freshness", "defects", "source"]
    assert [p.status for p in parts] == ["clean", "clean", "not_auto_verified"]
    assert "history store" in parts[2].note and "not compared with the draft" in parts[2].note
    assert "workbook" not in " ".join(p.ref + (p.note or "") for p in parts).lower()
    assert chart_block.chart_counts(b) == {"clean": 2, "flagged": 0, "not_auto_verified": 1}
    assert chart_block.chart_flags(b) == []


def test_the_series_file_lists_each_point_with_the_results_file_it_came_from(full):
    _, files = full
    import json
    data = json.loads(files["tbill_yields"]["json"])
    assert data["origin"] == "store" and [l["subject"] for l in data["lines"]] == ["91-day", "182-day", "364-day"]
    day, value, source, shown = data["lines"][0]["points"][-1]
    assert (day, source) == ("2026-11-30", "https://x/2026-11-30.pdf") and shown.endswith("%")


def test_a_store_not_updated_for_the_week_is_not_drawn_and_holds_the_section_up(tmp_path):
    path = tmp_path / "history.db"
    fill(path, last=date(2026, 11, 23))          # nothing dated from Saturday 28 Nov on
    b, files = build(path)
    assert (b["status"], b["png_sha256"], files) == ("not_drawn", None, {})
    parts = chart_block.chart_parts(b)
    assert [p.key for p in parts] == ["freshness", "defects"] and all(p.status == "flagged" for p in parts)
    assert chart_block.chart_counts(b) == {"clean": 0, "flagged": 2, "not_auto_verified": 0}
    assert any(f.kind == "stale" for f in chart_block.chart_flags(b))


def test_an_empty_store_is_not_drawn_with_a_reason_per_line(tmp_path):
    b, files = build(tmp_path / "history.db")
    assert b["status"] == "not_drawn" and files == {}
    assert sum("holds no confirmed points" in d["message"] for d in b["defects"]) == 3
    assert b["window"] is None and b["newest_date"] is None


def test_a_gap_is_listed_and_flags_the_points_item_but_the_chart_is_drawn(tmp_path):
    path = tmp_path / "history.db"
    fill(path, skip={date(2026, 3, 2), date(2026, 3, 9)})
    b, files = build(path)
    assert b["status"] == "drawn" and "tbill_yields" in files
    flagged = [f for f in chart_block.chart_flags(b) if f.kind == "series_defect"]
    assert len(flagged) == 3 and all("2026-03-16" in f.message for f in flagged)    # one per tenor, all on the one item
    assert {f.subject for f in flagged} == {"chart_tbill_yields#defects"}
    assert chart_block.chart_counts(b) == {"clean": 1, "flagged": 1, "not_auto_verified": 1}


def test_a_replay_of_an_earlier_week_is_the_chart_it_was_then(tmp_path):
    path = tmp_path / "history.db"
    fill(path)
    b, _ = build(path, week=date(2026, 6, 26))
    assert b["status"] == "drawn" and b["newest_date"] == "2026-06-29"


def test_the_files_are_stored_and_read_back_under_the_run_id(full, tmp_path):
    b, files = full
    review = SimpleNamespace(run_id=7)
    chart_files.attach(review, files)
    chart_files.persist(review, tmp_path)
    assert chart_files.read_png(7, "tbill_yields", b["png_sha256"], tmp_path) == files["tbill_yields"]["png"]
    assert chart_files.read_series(7, "tbill_yields", b["series_sha256"], tmp_path) == files["tbill_yields"]["json"]


def _exported(block, tmp_path, run_id=7):
    review = SimpleNamespace(run_id=run_id, section={"blocks": [block]}, review_items=[])
    doc = Document()
    export._chart(doc, block["caption"], block, review, tmp_path)
    return doc


def test_the_word_file_prints_the_lead_in_the_picture_and_the_store_source_line(full, tmp_path):
    b, files = full
    review = SimpleNamespace(run_id=7)
    chart_files.attach(review, files)
    chart_files.persist(review, tmp_path)
    doc = _exported(b, tmp_path)
    texts = [p.text for p in doc.paragraphs]
    assert texts[0] == b["caption"] and texts[-1] == sb.SOURCE_LINE
    assert len(doc.inline_shapes) == 1 and export.CHART_NOT_VERIFIED not in texts


def test_a_missing_picture_file_gives_the_placeholder_not_a_picture(full, tmp_path):
    doc = _exported(full[0], tmp_path)
    assert len(doc.inline_shapes) == 0 and any(t.startswith("[Chart to add") for t in (p.text for p in doc.paragraphs))


def test_a_closed_week_draws_the_chart_and_flags_its_freshness_for_the_analyst(tmp_path):
    path = tmp_path / "history.db"
    fill(path, last=date(2026, 11, 23))
    blocks, files = sb.store_chart_blocks(path, FRIDAY, specs=(SPEC,), closed=True)
    b = blocks[0]
    assert b["status"] == "drawn" and "tbill_yields" in files
    flags = [f for f in chart_block.chart_flags(b) if f.kind == "stale"]
    assert len(flags) == 3 and "market was closed" in flags[0].message
    assert chart_block.chart_counts(b)["flagged"] == 1       # the freshness item, flagged for the analyst to accept
