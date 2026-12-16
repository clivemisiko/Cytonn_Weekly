"""The money-market chart: five bars drawn from the paragraph's own figures (charts/mmf_block.py, charts/draw_mmf.py)."""

from datetime import date
from decimal import Decimal

import pytest

from cytonn_weekly.charts import draw_mmf, mmf_block, store as chart_store
from cytonn_weekly.charts.block import chart_counts, chart_parts
from cytonn_weekly.review.model import NOT_AUTO_VERIFIED

WEEK = date(2026, 11, 27)
PUBLISHED = (("cmmf", 11.1), ("top5", 10.96), ("yield_364", 9.0), ("placements", 9.0), ("yield_91", 8.7))


def figures(values=PUBLISHED):
    return [{"key": k, "value": v, "display": f"{v}%"} for k, v in values]


def test_axis_follows_the_published_chart():
    assert draw_mmf.y_axis([Decimal(v) for v in ("11.1", "10.9", "9.0", "9.0", "8.7")]) == (5, 13)


@pytest.mark.parametrize("low,high,expected", [("8.0", "10.0", (5, 13)), ("9.5", "12.5", (5, 15)), ("1.5", "3.0", (1, 5))])
def test_axis_has_odd_ends_and_room_for_the_labels(low, high, expected):
    bottom, top = draw_mmf.y_axis([Decimal(low), Decimal(high)])
    assert (bottom, top) == expected
    assert bottom % 2 == 1 and top % 2 == 1 and top >= float(high) + 1.5


def test_bars_come_in_the_published_order_with_their_labels():
    bars, why = mmf_block.bars_from(figures())
    assert why is None
    assert [b.key for b in bars] == ["cmmf", "top5", "yield_364", "placements", "yield_91"]
    assert [mmf_block.shown(b.value) for b in bars] == ["11.1%", "11.0%", "9.0%", "9.0%", "8.7%"]     # 10.96 rounds half up to 11.0


def test_the_bars_after_cytonns_run_highest_first_as_issue_49_has_placements_before_a_lower_364_day_yield():
    bars, _ = mmf_block.bars_from(figures((("cmmf", 11.2), ("top5", 10.8), ("yield_364", 8.98), ("placements", 9.0), ("yield_91", 8.74))))
    assert [b.key for b in bars] == ["cmmf", "top5", "placements", "yield_364", "yield_91"]


@pytest.mark.parametrize("drop", ["cmmf", "yield_91", "yield_364", "placements", "top5"])
def test_a_missing_figure_means_no_chart(drop):
    block, files, why = mmf_block.build(figures([p for p in PUBLISHED if p[0] != drop]), WEEK)
    assert block is None and files == {} and "no figure for" in why


def test_an_implausible_figure_means_no_chart():
    block, files, why = mmf_block.build(figures([("cmmf", 111.0), *PUBLISHED[1:]]), WEEK)
    assert block is None and "outside" in why


def test_drawn_block_has_the_chart_machinery_shape():
    block, files, why = mmf_block.build(figures(), WEEK)
    assert why is None and files["png"][:8] == b"\x89PNG\r\n\x1a\n"
    assert block["status"] == "drawn" and block["chart_id"] == "money_market" and block["id"] == "chart_money_market"
    assert block["print_caption"] is False and block["origin"] == "store"
    assert block["png_sha256"] == chart_store.sha256(files["png"]) and block["series_sha256"] == chart_store.sha256(files["json"])
    assert [l["latest"]["display"] for l in block["lines"]] == ["11.1%", "11.0%", "9.0%", "9.0%", "8.7%"]
    assert chart_store._known("money_market") == "money_market"


def test_review_items_are_not_auto_verified_and_never_flagged():
    block, _, _ = mmf_block.build(figures(), WEEK)
    parts = chart_parts(block)
    assert len(parts) == 2 and {p.status for p in parts} == {NOT_AUTO_VERIFIED}
    assert chart_counts(block)[NOT_AUTO_VERIFIED] == 2


def test_labels_sit_above_the_bars_and_the_cytonn_bar_is_yellow():
    bars, _ = mmf_block.bars_from(figures())
    fig = draw_mmf.figure(bars)
    ax = fig.axes[0]
    labels = [t for t in ax.texts if (t.get_gid() or "").startswith("bar-label-")]
    assert [t.get_text() for t in labels] == ["11.1%", "11.0%", "9.0%", "9.0%", "8.7%"]
    assert all(t.get_zorder() >= 5 for t in labels)
    colours = [p.get_facecolor()[:3] for p in ax.patches]
    assert colours[0] == (1.0, 1.0, 0.0) and len(set(colours[1:])) == 1
    assert ax.get_ylim() == (5, 13)
