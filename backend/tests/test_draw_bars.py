"""The monthly-change bar chart (charts/draw_bars.py): the axis, the printed figures, the PNG, and that a series with no bars is
never drawn.  Invented points only; no store."""

import struct
from datetime import date, timedelta
from decimal import Decimal

import pytest

from cytonn_weekly.charts import draw_bars as db
from cytonn_weekly.charts.series import Defect
from cytonn_weekly.charts.store_series import TBILL_GROWTH, StoreLine, StorePoint, StoreSeries
from cytonn_weekly.common import report_theme as theme

FRIDAY = date(2026, 11, 27)


def series(blocking=False, value=lambda day: Decimal("8") + Decimal(day.month % 3) / 10):
    pts, day = [], date(2025, 9, 1)
    while day <= date(2026, 11, 30):
        pts.append(StorePoint(day, value(day), f"https://x/{day}.pdf"))
        day += timedelta(days=7)
    defects = (Defect("stale", "stale", (), True),) if blocking else ()
    return StoreSeries(TBILL_GROWTH, FRIDAY, (StoreLine("91-day", tuple(pts)),), defects)


def test_the_published_chart_s_axis_comes_out_of_its_own_bars():
    assert db.y_axis(-10.6, 73.2) == (-30, 80, 10)        # issue 901: (30.0) to 80.0 in tens


def test_a_small_range_takes_a_smaller_step_and_still_holds_zero():
    bottom, top, step = db.y_axis(-3.1, 2.0)
    assert step == 1 and bottom == -5 and top >= 2 and (top - bottom) / step <= db.MAX_TICKS
    assert db.y_axis(1.0, 4.0)[0] == 0                    # every bar a rise: the axis starts at zero


def test_figures_are_printed_as_the_published_chart_prints_them():
    assert db.bps_label(Decimal("73.2")) == "73.2"
    assert db.bps_label(Decimal("-8.35")) == "(8.4)"       # half up, away from zero
    assert db.bps_label(Decimal("0.04")) == "0.0" and db.bps_label(Decimal("-0.04")) == "0.0"
    assert [db.tick_label(v) for v in (-30, 0, 80)] == ["(30.0)", "-", "80.0"]


def test_one_bar_a_month_green_for_a_rise_and_red_for_a_fall():
    fig = db.figure(series())
    ax = fig.axes[0]
    rects = ax.patches
    assert len(rects) == 13
    labels = [t.get_text() for t in ax.get_xticklabels()]
    assert labels[0] == "Nov-25" and labels[-1] == "Nov\nMTD" and "Sept-26" in labels
    from matplotlib.colors import to_hex
    for r in rects:
        want = theme.GREEN if r.get_height() >= 0 else theme.RED
        assert to_hex(r.get_facecolor()).lower() == want.lower()
    printed = [t.get_text() for t in ax.texts if (t.get_gid() or "").startswith("bar-label-")]
    assert len(printed) == 13 and any(p.startswith("(") for p in printed)


def test_the_png_is_six_by_three_inches_at_200_dpi():
    png = db.render_png(series())
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", png[16:24])
    assert (width, height) == (1200, 600)


def test_the_alt_text_names_the_months_and_the_latest_change():
    alt = db.alt_text(series())
    assert alt.startswith(TBILL_GROWTH.caption) and "Nov-25" in alt and "Nov MTD" in alt and "bps" in alt


def test_a_blocked_series_or_a_missing_month_is_never_drawn():
    with pytest.raises(ValueError):
        db.figure(series(blocking=True))
    gap = series(value=lambda d: Decimal("8"))
    hole = StoreSeries(gap.spec, gap.week_ending, (StoreLine("91-day", tuple(p for p in gap.lines[0].points if p.day.month != 3)),), ())
    with pytest.raises(ValueError):
        db.figure(hole)
