"""The import cover chart (charts/draw_dual.py): the two axes, the printed labels, the statutory line, the PNG, and that a blocked
series is never drawn.  Invented points only; no store."""

import struct
from datetime import date, timedelta
from decimal import Decimal

import pytest

from cytonn_weekly.charts import draw_dual as dd
from cytonn_weekly.charts.series import Defect
from cytonn_weekly.charts.store_series import IMPORT_COVER, StoreLine, StorePoint, StoreSeries

FRIDAY = date(2026, 11, 27)


def series(blocking=False, months_end="5.9", reserves_end="14605"):
    months, reserves, day, n = [], [], date(2024, 11, 7), 0
    while day <= date(2026, 11, 12):
        last = day + timedelta(days=7) > date(2026, 11, 12)
        months.append(StorePoint(day, Decimal(months_end) if last else Decimal("5.5") + Decimal(n % 5) / 10, f"https://x/{day}.pdf"))
        reserves.append(StorePoint(day, Decimal(reserves_end) if last else Decimal("13500") + n * 10, f"https://x/{day}.pdf"))
        day, n = day + timedelta(days=7), n + 1
    defects = (Defect("stale", "stale", (), True),) if blocking else ()
    return StoreSeries(IMPORT_COVER, FRIDAY, (StoreLine("Months of import cover", tuple(months)), StoreLine("Forex reserves", tuple(reserves))), defects)


def test_the_months_axis_holds_the_statutory_line_and_runs_to_the_whole_number_above_the_highest_point():
    assert dd.months_axis(4.9, 6.6) == (2, 7, [2 + n / 2 for n in range(11)])   # the published chart's 2.0 to 7.0, by 0.5
    assert dd.months_axis(3.2, 6.9)[0] == 1 and dd.months_axis(5.0, 6.95)[1] == 8    # a point within 0.15 of the top adds a tick


def test_the_reserves_axis_runs_from_zero_in_twos_with_a_step_of_headroom():
    assert dd.reserves_axis(15.3) == (18, [0, 2, 4, 6, 8, 10, 12, 14, 16, 18])      # the published chart's 0 to 18


def test_labels_are_worked_out_from_the_decimals_and_rounded_half_up():
    assert dd.label(Decimal("6.05")) == "6.1" and dd.label(dd.billions(Decimal("15042"))) == "15.0"
    assert dd.label(dd.billions(Decimal("14950"))) == "15.0"


def test_two_lines_two_axes_the_statutory_line_and_an_end_label_on_each():
    fig = dd.figure(series())
    ax, ax2 = fig.axes
    assert ax2.get_ylim() == (0, 18) and ax.get_ylim()[0] == 2
    assert [t.get_text() for t in ax.texts if t.get_gid() == "statutory-label"] == ["4.0"]
    assert [t.get_text() for t in fig.legends[0].get_texts()] == list(dd.LEGEND)
    assert (ax.get_ylabel(), ax2.get_ylabel()) == dd.AXIS_TITLES and ax2.get_yticklabels()[-1].get_text() == "18.0"
    ends = {t.get_gid(): t.get_text() for a in (ax, ax2) for t in a.texts if (t.get_gid() or "").startswith("end-label-")}
    assert ends == {"end-label-months": "5.9", "end-label-reserves": "14.6"}
    assert any(l.get_gid() == "statutory-line" and list(l.get_ydata()) == [4.0, 4.0] for l in ax.lines)


def test_the_end_labels_never_meet_and_sit_inside_the_picture_whenever_the_lines_finish():
    for months_end, reserves_end in (("6.0", "14400"), ("5.0", "10000"), ("6.5", "5000")):
        fig = dd.figure(series(months_end=months_end, reserves_end=reserves_end))   # together, apart, and in either order
        fig.canvas.draw()
        boxes = sorted((t.get_window_extent() for a in fig.axes for t in a.texts if (t.get_gid() or "").startswith("end-label-")),
                       key=lambda b: b.y0)
        assert len(boxes) == 2 and boxes[1].y0 >= boxes[0].y1                       # one above the other, not overlapping
        plot_right = fig.axes[0].get_window_extent().x1
        assert all(b.x1 <= plot_right + 1 for b in boxes)                           # inside the plot, clear of the right axis' numbers


def test_the_statutory_label_sits_on_its_line():
    fig = dd.figure(series())
    ax = fig.axes[0]
    label = next(t for t in ax.texts if t.get_gid() == "statutory-label")
    assert label.get_va() == "bottom"


def test_the_png_is_six_by_three_inches_at_200_dpi():
    png = dd.render_png(series())
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", png[16:24]) == (1200, 720)


def test_the_alt_text_names_both_series_and_the_latest_figures():
    alt = dd.alt_text(series())
    assert alt.startswith(IMPORT_COVER.caption) and "5.9 months" in alt and "USD 14.6 billion" in alt and "4.0 months" in alt


def test_a_blocked_series_is_never_drawn():
    with pytest.raises(ValueError):
        dd.figure(series(blocking=True))
