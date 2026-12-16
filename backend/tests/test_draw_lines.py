"""The several-line chart (charts/draw_lines.py): the axis, the end-label spacing, the title, the PNG, and that a blocked series
is never drawn.  Invented points only; no store."""

import struct
from datetime import date, timedelta
from decimal import Decimal

import pytest

from cytonn_weekly.charts import draw_lines as dl
from cytonn_weekly.charts.series import Defect
from cytonn_weekly.charts.store_series import TBILL_YIELDS, StoreLine, StorePoint, StoreSeries

FRIDAY = date(2026, 11, 27)
LAST = {"91-day": "8.75", "182-day": "8.85", "364-day": "9.03"}     # finish within 0.3 of each other


def series(blocking=False, last=LAST):
    lines = []
    for name, end in last.items():
        pts = []
        day, n = date(2024, 11, 4), 0
        while day <= date(2026, 11, 30):
            wave = Decimal(n % 9) / 10                                  # a wobble, then the real figure for the last month
            pts.append(StorePoint(day, Decimal(end) + wave if day < date(2026, 11, 1) else Decimal(end), f"https://x/{day}.pdf"))
            day, n = day + timedelta(days=7), n + 1
        lines.append(StoreLine(name, tuple(pts)))
    defects = (Defect("stale", "stale", (), True),) if blocking else ()
    return StoreSeries(TBILL_YIELDS, FRIDAY, tuple(lines), defects)


def test_the_axis_runs_in_fives_with_a_step_of_headroom():
    assert dl.y_axis(7.5, 13.0) == (5, 20, [5, 10, 15, 20])     # #49.2026's 5.0% to 20.0%
    assert dl.y_axis(7.4, 15.0) == (5, 20, [5, 10, 15, 20]) and dl.y_axis(10.0, 16.4) == (10, 25, [10, 15, 20, 25])


def test_each_line_is_one_point_a_month_the_mean_of_its_auctions():
    got = dl.monthly(series().lines[0].points)
    assert got[0][0] == date(2024, 11, 1) and got[-1] == (date(2026, 11, 1), Decimal("8.75")) and len(got) == 25
    nov = [p.value for p in series().lines[0].points if p.day < date(2024, 12, 1)]
    assert got[0][1] == sum(nov) / len(nov)


def test_the_ticks_are_every_month_from_the_window_start_to_the_report_month():
    got = dl.ticks(series())
    assert got[0] == date(2024, 11, 1) and got[-1] == date(2026, 11, 1) and len(got) == 25
    assert [d.month for d in got[:4]] == [11, 12, 1, 2]


def test_end_labels_are_pushed_apart_but_far_apart_ones_stay_and_order_is_kept():
    assert dl.spread([100.0, 400.0], 26) == [100.0, 400.0]
    close = dl.spread([110.0, 100.0, 105.0], 26)               # input order: middle, lowest, between
    low, mid, between = close[1], close[0], close[2]
    assert low < between < mid
    assert between - low >= 25.999 and mid - between >= 25.999
    assert dl.spread([], 26) == []


def test_the_alt_text_names_the_papers_the_window_and_the_labels_as_printed():
    alt = dl.alt_text(series())
    assert "91-day, 182-day, 364-day" in alt and "November 2024 to November 2026" in alt and "average yield" in alt
    assert "91-day 8.8%" in alt and "182-day 8.9%" in alt and "364-day 9.0%" in alt     # half up, as the published labels


def test_the_picture_is_a_1200_by_600_png_and_the_same_every_time():
    first, again = dl.render_png(series()), dl.render_png(series())
    assert first[:8] == b"\x89PNG\r\n\x1a\n" and first == again
    width, height = struct.unpack(">II", first[16:24])
    assert (width, height) == (1200, 600)


def test_a_series_with_a_blocking_defect_is_never_drawn():
    with pytest.raises(ValueError, match="not drawn"):
        dl.render_png(series(blocking=True))


def test_the_end_labels_do_not_overlap_when_the_lines_finish_close_together():
    fig = dl.figure(series())
    renderer = fig.canvas.get_renderer()
    boxes = sorted((t.get_window_extent(renderer) for t in fig.axes[0].texts if str(t.get_gid()).startswith("end-label")),
                   key=lambda b: b.y0)
    assert len(boxes) == 3 and all(upper.y0 >= lower.y1 - 1 for lower, upper in zip(boxes, boxes[1:]))
    assert [t.get_text() for t in sorted((t for t in fig.axes[0].texts), key=lambda t: t.get_window_extent(renderer).y0)] == ["8.8%", "8.9%", "9.0%"]
